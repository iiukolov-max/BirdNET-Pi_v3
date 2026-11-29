#!/usr/bin/env python3
"""Date-ordered purge across Archive and Extracted/By_Date.

Oldest recording goes first, whichever folder its names live in. The audio of one
recording is one inode with several names (an Archive segment plus one By_Date name
per detection), so every name of an inode is removed in the same step: deleting a
single name frees no space. Each detection's PNG is removed with its audio.
A recording with any protected audio or PNG name is skipped whole.

Run directly for a dry run or a one-shot pass, or import purge() from the recorder.
"""
import argparse
import fcntl
import json
import re
import shutil
import stat
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from utils.helpers import get_settings  # noqa: E402

STAMP = re.compile(r'(\d{4}-\d{2}-\d{2})-birdnet-(\d{2}:\d{2}:\d{2})')
ARCHIVE_NAME = re.compile(
    r'^\d{4}-\d{2}-\d{2}-birdnet-\d{2}:\d{2}:\d{2}\.(flac|mp3|ogg|opus|wav)$')
AUDIO_EXT = {'.flac', '.mp3', '.ogg', '.opus', '.wav'}
DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
LOG = Path.home() / '.cache' / 'birdnet' / 'cleanup-by-date.jsonl'
LOCK = Path.home() / '.cache' / 'birdnet' / 'cleanup-by-date.lock'


def stamp(name):
    match = STAMP.search(name)
    return match.group(1) + ' ' + match.group(2) if match else None


def log(event, **data):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 512 * 1024:
            LOG.write_text('')
        with LOG.open('a') as handle:
            handle.write(json.dumps(dict(event=event,
                                         at=time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                                         **data), ensure_ascii=False) + '\n')
    except OSError:
        pass


def protected_paths():
    listing = HERE / 'disk_check_exclude.txt'
    if not listing.is_file():
        raise ValueError('Protection list missing; refusing purge')
    lines = listing.read_text().splitlines()
    if '##start' not in lines:
        raise ValueError('Protection list invalid; refusing purge')
    return set(lines)


def collect(conf):
    """Collect audio names and sort them by recording time."""
    rows = []
    archive = Path(conf['RECS_DIR']).expanduser() / 'Archive'
    if archive.is_dir() and not archive.is_symlink() and (archive / '.birdnet-archive').is_file():
        for entry in archive.iterdir():
            if not ARCHIVE_NAME.match(entry.name):
                continue
            try:
                info = entry.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                rows.append((stamp(entry.name), 0, entry, None,
                             (info.st_dev, info.st_ino), info.st_size))
    by_date = Path(conf['EXTRACTED']).expanduser() / 'By_Date'
    if by_date.is_dir() and not by_date.is_symlink():
        for day in by_date.iterdir():
            if day.is_symlink() or not day.is_dir() or not DAY.fullmatch(day.name):
                continue
            for species in day.iterdir():
                if species.is_symlink() or not species.is_dir():
                    continue
                for path in species.iterdir():
                    if path.suffix.lower() not in AUDIO_EXT:
                        continue
                    try:
                        info = path.lstat()
                    except FileNotFoundError:
                        continue
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    rows.append((stamp(path.name), 1, path,
                                 path.relative_to(by_date).as_posix(),
                                 (info.st_dev, info.st_ino), info.st_size))
    # Unknown timestamps last, so nothing unparsed is deleted ahead of real dates.
    rows.sort(key=lambda row: (row[0] is None, row[0] or '', row[1], str(row[2])))
    return rows


def groups_in_date_order(rows, protected):
    """Group names by inode, oldest recording first, dropping protected recordings."""
    grouped = {}
    order = []
    for row in rows:
        key = row[4]
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(row)
    for key in order:
        members = grouped[key]
        if any(member[3] is not None
               and (member[3] in protected or member[3] + '.png' in protected)
               for member in members):
            continue
        yield members


def spectrogram(path, relative):
    if relative is None:
        return None
    image = path.with_name(path.name + '.png')
    try:
        if stat.S_ISREG(image.lstat().st_mode):
            return image
    except FileNotFoundError:
        pass
    return None


def purge(trigger=None, target=None, batch=100, dry_run=False, limit=None,
          usage=shutil.disk_usage, conf=None):
    if batch < 1 or (limit is not None and limit < 1):
        raise ValueError('Batch and limit must be positive')
    # The recorder and cron share this lock.
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'skipped': 'another run holds the lock'}
        return purge_locked(trigger, target, batch, dry_run, limit, usage, conf)


def purge_locked(trigger, target, batch, dry_run, limit, usage, conf):
    conf = conf or get_settings()
    if trigger is None:
        trigger = int(conf.get('ARCHIVE_MAX_USED_PERCENT', '85'))
    if target is None:
        target = trigger
    if not 50 <= target <= trigger <= 95:
        raise ValueError('Invalid archive cleanup thresholds')
    base = Path(conf['RECS_DIR']).expanduser()
    disk = usage(base)
    low = max(disk.total * (100 - trigger) / 100, 512 * 1024 ** 2)
    goal = max(disk.total * (100 - target) / 100, 1024 ** 3)
    result = {'deleted_inodes': 0, 'deleted_names': 0, 'free_before': disk.free,
              'trigger_free': int(low), 'goal_free': int(goal), 'full': disk.free < low,
              'dry_run': dry_run, 'mode': conf.get('OPERATION_MODE', 'normal')}
    if disk.free >= low and not limit:
        return result

    rows = collect(conf)
    planned = []
    for members in groups_in_date_order(rows, protected_paths()):
        planned.append(members)
        if limit and len(planned) >= limit:
            break
    result['candidates'] = len(planned)
    if planned:
        result['oldest'] = str(planned[0][0][2])
        result['newest'] = str(planned[-1][0][2])
    if dry_run:
        result['order'] = [str(members[0][2]) for members in planned]
        result['deleted_inodes'] = len(planned)
        result['deleted_names'] = sum(
            1 + (spectrogram(path, relative) is not None)
            for members in planned for _, _, path, relative, _, _ in members
        )
        log('cleanup_dry_run', candidates=result['candidates'], mode=result['mode'],
            oldest=result.get('oldest'), newest=result.get('newest'))
        return result

    names = 0
    done = 0
    for index, members in enumerate(planned):
        if index and index % batch == 0:
            disk = usage(base)
            if disk.free >= goal:
                break
        for _, _, path, relative, identity, _ in members:
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if (info.st_dev, info.st_ino) != identity or not stat.S_ISREG(info.st_mode):
                continue
            image = spectrogram(path, relative)
            # Remove the regenerable image first so an interrupted purge leaves
            # the audio available for retry. Never advance after an I/O error.
            for entry in (image, path):
                if entry is None:
                    continue
                try:
                    entry.unlink()
                except FileNotFoundError:
                    continue
                except OSError as error:
                    log('cleanup_unlink_failed', path=str(entry), error=str(error))
                    raise
                names += 1
        done += 1

    result.update(deleted_inodes=done, deleted_names=names)
    disk = usage(base)
    result['free_after'] = disk.free
    result['full'] = disk.free < low
    log('cleanup', **result)
    if disk.free < goal and not limit:
        raise RuntimeError('Archive cleanup cannot restore free-space reserve; recording paused')
    return result


def main():
    parser = argparse.ArgumentParser(description='Date-ordered purge of BirdNET recordings')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--limit', type=int, default=None,
                        help='inspect or delete at most N recordings')
    parser.add_argument('--trigger', type=int, default=None,
                        help='start when disk use reaches this percent')
    parser.add_argument('--target', type=int, default=None,
                        help='delete until disk use drops to this percent')
    parser.add_argument('--batch', type=int, default=100)
    args = parser.parse_args()

    try:
        result = purge(trigger=args.trigger, target=args.target, batch=args.batch,
                       dry_run=args.dry_run, limit=args.limit)
    except RuntimeError as error:
        print(json.dumps({'error': str(error)}))
        raise
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
