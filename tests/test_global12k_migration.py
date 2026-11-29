from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from migrate_global12k_config import migrate
from utils.v3_taxonomy import GLOBAL_12K, PREVIEW


class Global12KMigrationTest(unittest.TestCase):
    def test_preview_model_and_geomodel_change_without_rewriting_other_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'birdnet.conf'
            before = (f'MODEL="{PREVIEW}"\nGEO_MODEL=v3.0.4\n'
                      'ANALYSIS_BACKEND="remote"\nREMOTE_ANALYSIS_IP="192.168.1.8"\n'
                      'REMOTE_ANALYSIS_BATCH=20\nSF_THRESH=0.07\n')
            path.write_text(before)
            path.chmod(0o600)
            migrate(path)
            expected = before.replace(f'"{PREVIEW}"', GLOBAL_12K).replace('v3.0.4', 'v3.0.5')
            self.assertEqual(path.read_text(), expected)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            modified = path.stat().st_mtime_ns
            migrate(path)
            self.assertEqual(path.stat().st_mtime_ns, modified)

    def test_legacy_model_and_disabled_geomodel_stay_selected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'birdnet.conf'
            config = 'MODEL=BirdNET_GLOBAL_6K_V2.4_Model_FP16\nGEO_MODEL=off\n'
            path.write_text(config)
            migrate(path)
            self.assertEqual(path.read_text(), config)
