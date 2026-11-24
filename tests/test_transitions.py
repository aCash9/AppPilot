import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.transitions import list_transitions, run_transition


class TransitionMemoryTests(unittest.TestCase):
    def test_only_verified_result_saves_memory_and_recall_uses_live_controller(self):
        backend = Mock()
        backend.transition.side_effect = [
            {'verified': False, 'action': 'not_attempted'},
            {'verified': True, 'action': 'tapped'},
            {'verified': False, 'action': 'tapped'},
        ]
        device = 'android:emulator-5554'
        options = SimpleNamespace(app='com.qa.app', name='open-search', command='learn-transition',
                                  timeout_ms=500, start=('identifier', 'home'),
                                  target=('identifier', 'search'), expected=('identifier', 'field'))
        with tempfile.TemporaryDirectory() as directory, patch(
                'app_pilot.transitions.state_root', return_value=Path(directory)), patch(
                'app_pilot.transitions.app_info', return_value={'build': '1', 'version': '1.0'}):
            self.assertFalse(run_transition(backend, device, options)['memory_saved'])
            self.assertEqual(list_transitions(device, options.app)['transitions'], [])
            self.assertTrue(run_transition(backend, device, options)['memory_saved'])
            self.assertEqual(list_transitions(device, options.app)['transitions'], ['open-search'])
            options.command = 'recall-transition'
            self.assertFalse(run_transition(backend, device, options)['verified'])
            self.assertEqual(backend.transition.call_args_list[1], backend.transition.call_args_list[2])
            record = json.loads(next(Path(directory).rglob('*.json')).read_text())
            self.assertEqual(record['expected'], {'identifier': 'field'})
