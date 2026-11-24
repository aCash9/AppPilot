import base64
import json
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.android import Backend
from app_pilot.core import QAError


class AndroidTransitionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.backend = Backend('emulator-5554', tmp.name)
        self.start = {'text': 'Home'}
        self.target = {'identifier': 'example.app:id/go'}
        self.expected = {'text': 'Résumé'}

    def transition(self):
        return self.backend.transition('example.app', self.start, self.target, self.expected, 4000)

    @patch('app_pilot.android.run')
    def test_single_scoped_request_with_exact_selectors(self, run):
        result = dict(verified=True, action='tapped', reason='expected_visible')
        run.side_effect = ['package:/helper.apk',
                           'INSTRUMENTATION_RESULT: qa_status=ok\nINSTRUMENTATION_RESULT: data=' + json.dumps(result)]
        self.assertEqual(self.transition(), result)
        command = shlex.split(run.call_args.args[0][-1])
        self.assertIn('ui.transition', command)
        payload = json.loads(base64.b64decode(command[command.index('payload') + 1]))
        self.assertEqual(payload, dict(app='example.app', start=self.start, target=self.target,
                                       expected=self.expected, timeout_ms=4000))
        self.assertEqual(run.call_count, 2)

    @patch('app_pilot.android.run')
    def test_transport_failure_never_replays_a_tap(self, run):
        run.side_effect = ['package:/helper.apk', QAError('timeout', 'runner lost')]
        result = self.transition()
        self.assertIs(result['verified'], False)
        self.assertEqual(result['action'], 'unknown')
        self.assertEqual(run.call_count, 2)

    @patch('app_pilot.android.run')
    def test_malformed_result_cannot_verify(self, run):
        run.side_effect = ['package:/helper.apk',
                           'INSTRUMENTATION_RESULT: qa_status=ok\nINSTRUMENTATION_RESULT: data={"verified":"true"}']
        result = self.transition()
        self.assertIs(result['verified'], False)
        self.assertEqual(result['action'], 'unknown')
