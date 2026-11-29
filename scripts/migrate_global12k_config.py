#!/usr/bin/env python3
"""Migrate Preview model selections while preserving user settings."""
import argparse
from pathlib import Path

from model_switch import atomic, replace, values
from utils.v3_taxonomy import GLOBAL_12K, PREVIEW


def migrate(path):
    original = path.read_text()
    settings = values(original)
    updated = original
    if settings.get('MODEL') == PREVIEW:
        updated = replace(updated, 'MODEL', GLOBAL_12K)
        if 'GEO_MODEL' not in settings:
            marker = Path('/etc/birdnet/geomodel-v3.enabled')
            updated = replace(updated, 'GEO_MODEL', 'v3.0.5' if marker.is_file() else 'legacy')
    if settings.get('GEO_MODEL') == 'v3.0.4':
        updated = replace(updated, 'GEO_MODEL', 'v3.0.5')
    if updated != original:
        atomic(path, updated)
        print('Migrated BirdNET model settings to Global 12K and Geomodel 3.0.5')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('configuration', type=Path)
    migrate(parser.parse_args().configuration)
