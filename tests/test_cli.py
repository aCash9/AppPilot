import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.archive.cli import main, execute_batch
from app_pilot.core import QAError


class CLITests(unittest.TestCase):
    def test_ui_query_sends_identifier_to_screen_backend(self):
        backend = unittest.mock.Mock()
        backend.execute.return_value = {'elements': [{'identifier': 'qa.tap', 'hittable': True}]}
        with patch('app_pilot.archive.cli.get_backend', return_value=backend), patch('app_pilot.archive.cli.emit'):
            status = main(['ui-query', '--device', 'ios-sim:fixture', '--app', 'org.qa.fixture',
                           '--identifier', 'qa.tap'])
        self.assertEqual(status, 0)
        backend.execute.assert_called_once_with('ui.screen', {'app': 'org.qa.fixture', 'identifier': 'qa.tap'})

    def test_device_is_required_before_backend_creation(self):
        with patch('app_pilot.archive.cli.get_backend') as backend, patch('sys.stdout'):
            self.assertEqual(main(['call', 'apps.list']), 2)
            backend.assert_not_called()

    def test_batch_preflights_later_step_before_mutation(self):
        backend = unittest.mock.Mock()
        steps = [{'operation': 'apps.launch', 'args': {'app': 'com.example.qa'}},
                 {'operation': 'ui.tap', 'args': {'x': 1}}]
        with self.assertRaises(QAError):
            execute_batch(backend, steps)
        backend.execute.assert_not_called()

    def test_batch_stops_at_first_failure(self):
        backend = unittest.mock.Mock()
        backend.execute.side_effect = [{'apps': []}, QAError('device_error', 'lost device'), {'never': True}]
        result = execute_batch(backend, [{'operation': 'apps.list'}, {'operation': 'ui.tree'}, {'operation': 'apps.list'}])
        self.assertFalse(result['ok'])
        self.assertEqual(len(result['steps']), 2)
        self.assertEqual(backend.execute.call_count, 2)

    def test_call_preserves_unicode_and_reports_backend_error(self):
        backend = unittest.mock.Mock()
        backend.execute.side_effect = QAError('setup_required', 'helper is missing')
        with patch('app_pilot.archive.cli.get_backend', return_value=backend), patch('app_pilot.archive.cli.emit') as emit:
            status = main(['call', 'input.text', '--device', 'android:fixture', '--args', '{"text":"日本語"}'])
        self.assertEqual(status, 2)
        backend.execute.assert_called_once_with('input.text', {'text': '日本語'})
        self.assertEqual(emit.call_args.args[0]['error']['code'], 'setup_required')

    def test_malformed_json_fails_without_device_contact(self):
        with patch('app_pilot.archive.cli.get_backend') as backend, patch('app_pilot.archive.cli.emit'):
            status = main(['call', 'ui.tree', '--device', 'android:fixture', '--args', 'not-json'])
        self.assertEqual(status, 2)
        backend.assert_not_called()

    def test_batch_refuses_switching_away_from_selected_emulator(self):
        default = unittest.mock.Mock()
        other = unittest.mock.Mock(); other.execute.return_value = {'apps': []}
        with patch('app_pilot.archive.cli.get_backend', return_value=other) as select:
            with self.assertRaises(QAError):
                execute_batch(default, [{'delay_ms': 0}, {'device': 'ios-sim:fixture', 'operation': 'apps.list'}])
        default.execute.assert_not_called()
        select.assert_not_called()

    def test_batch_invalid_later_device_prevents_first_mutation(self):
        backend = unittest.mock.Mock()
        with self.assertRaises(QAError):
            execute_batch(backend, [{'operation': 'apps.launch', 'args': {'app': 'org.qa.fixture'}},
                                   {'device': 'guessed', 'operation': 'apps.list'}])
        backend.execute.assert_not_called()


if __name__ == '__main__':
    unittest.main()
