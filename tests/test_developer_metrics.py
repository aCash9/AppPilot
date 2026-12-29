import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.archive import cli


class DeveloperMetricsTests(unittest.TestCase):
    def test_cli_renders_batch_and_failed_command_without_arguments(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp)
            (root / 'evidence').mkdir()
            common = ['--device', 'android:emulator-5554', '--run-dir', tmp, '--step', '1']
            batch = root / 'batch.json'
            batch.write_text(json.dumps([{'operation': 'input.text', 'args': {'text': 'secret-value'}}]))
            with patch.object(cli, 'get_backend'), patch.object(cli, 'dispatch', return_value={}):
                self.assertEqual(cli.main(['batch', '--file', str(batch)] + common), 0)
            self.assertEqual(cli.main(['ui-query'] + common), 2)
            self.assertEqual(cli.main(['developer-metrics', '--run-dir', tmp]), 0)
            report = (root / 'developer-metrics.md').read_text()
            for label in ('Batch item 1 · input.text', 'incomplete', '| 1 | 2 |', 'Recorded 2 device commands'):
                self.assertIn(label, report)
            for artifact in [root / 'developer-metrics.md', *(root / '.command-timings').glob('*.json')]:
                self.assertNotIn('secret-value', artifact.read_text())
            self.assertEqual(cli.main(['developer-metrics', '--run-dir', tmp]), 2)
