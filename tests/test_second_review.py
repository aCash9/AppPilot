import base64
import json
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.ios import Backend
from app_pilot.core import QAError
from app_pilot.reporting import generate_report

class ReviewTests(unittest.TestCase):
    def test_unique_semantic_recovery_and_no_crash_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'test.xctestrun'
            source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': 'Tests.xctest'}}))
            backend = Backend('SIM-ID', root)
            def marker(value):
                return 'APP_PILOT_RESULT:' + base64.b64encode(json.dumps(value).encode()).decode()
            old = {'ref':'old', 'identifier':'amount', 'type':49}
            new = dict(old, ref='new')
            with patch.dict('os.environ', {'APP_PILOT_XCTESTRUN':str(source)}), patch('app_pilot.ios.run') as run:
                run.return_value = marker({'elements':[old]})
                backend.native('ui.tree', {'app':'org.qa'})
                run.side_effect = [marker({'error':'Stale or ambiguous ref','code':'driver_error'}), marker({'elements':[new]}), marker({'performed':'input.fill'})]
                result = backend.native('input.fill', {'app':'org.qa','ref':'old','text':'123'})
                self.assertIn('ref_recovery', result)
                self.assertEqual(run.call_count, 4)
                run.reset_mock(); run.side_effect = None; run.return_value = 'runner crashed'
                with self.assertRaises(QAError) as error:
                    backend.native('ui.tap', {'app':'org.qa','ref':'new'})
                self.assertEqual(error.exception.code, 'xctest_no_result')
                self.assertEqual(run.call_count, 1)
                self.assertIn('unknown', error.exception.details['action_outcome'])

    def test_combined_tap_never_retries_failed_observation_after_tap(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'test.xctestrun'
            source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': 'Tests.xctest'}}))
            backend = Backend('SIM', root)
            payload = {'error': 'Stale or ambiguous ref', 'failed_index': 1,
                       'results': [{'index': 0, 'op': 'ui.tap', 'result': {'performed': 'ui.tap'}}]}
            marker = 'APP_PILOT_RESULT:' + base64.b64encode(json.dumps(payload).encode()).decode()
            with patch.dict('os.environ', {'APP_PILOT_XCTESTRUN': str(source)}), patch(
                    'app_pilot.ios.run', return_value=marker) as run:
                with self.assertRaises(QAError):
                    backend.native('ui.tap', {'app': 'org.qa', 'ref': 'old'}, then_screen=True)
                self.assertEqual(run.call_count, 1)

    def test_report_renders_supplied_context_without_placeholders(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); source=root/'steps.json'; output=root/'report.md'
            source.write_text(json.dumps({'steps':[], 'environment':{'build':'17'}, 'findings':['Validation rejected zero'], 'limitations':['Cloud sync not tested'], 'cleanup_authorized':True}))
            generate_report(source, output, 'Payment')
            text=output.read_text()
            self.assertIn('build: 17',text); self.assertIn('Validation rejected zero',text)
            self.assertIn('Cleanup authorized: true',text); self.assertNotIn('Complete these',text)
