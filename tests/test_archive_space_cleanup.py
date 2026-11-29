"""The archive recorder removes only complete, unprotected recording groups."""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from archive_recording import cleanup
import cleanup_by_date


class ArchiveSpaceCleanupTest(unittest.TestCase):
    def test_purge_keeps_audio_and_png_together(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            archive = base / 'Archive'
            archive.mkdir()
            (archive / '.birdnet-archive').touch()
            species = base / 'Extracted/By_Date/2026-11-01/Bird'
            species.mkdir(parents=True)
            old = archive / '2026-11-01-birdnet-08:00:00.flac'
            newer = archive / '2026-11-01-birdnet-08:01:00.flac'
            extracted = species / ('Bird-89-' + old.name)
            png = extracted.with_name(extracted.name + '.png')
            orphan = species / 'orphan.flac.png'
            for file in (old, newer, png, orphan):
                file.touch()
            os.link(old, extracted)
            conf = {'RECS_DIR': str(base), 'EXTRACTED': str(base / 'Extracted'),
                    'OPERATION_MODE': 'archive'}
            protected = {png.relative_to(base / 'Extracted/By_Date').as_posix()}

            def usage(_):
                return SimpleNamespace(total=64 * 1024**3,
                                       free=0 if old.exists() else 6 * 1024**3)

            with patch.object(cleanup_by_date, 'LOCK', base / 'clean.lock'), \
                    patch.object(cleanup_by_date, 'LOG', base / 'clean.jsonl'), \
                    patch.object(cleanup_by_date, 'protected_paths', return_value=protected), \
                    patch('archive_recording.log'):
                plan = cleanup_by_date.purge(92, batch=1, dry_run=True, usage=usage, conf=conf)
                self.assertEqual(plan['order'], [str(newer)])
                self.assertTrue(all(file.exists() for file in (old, extracted, png)))
                protected.clear()
                self.assertEqual(cleanup(archive, 92, 92, batch=1, usage=usage, conf=conf), 1)
            self.assertFalse(any(file.exists() for file in (old, extracted, png)))
            self.assertTrue(newer.exists())
            self.assertTrue(orphan.exists())
