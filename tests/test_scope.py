from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.archive.cli import get_backend, capability_report, discover, main
from app_pilot.core import FIELDS, QAError


class LocalEmulatorScopeTests(unittest.TestCase):
    def test_unrelated_commands_are_not_exposed(self):
        for operation in FIELDS:
            self.assertFalse(operation.startswith(('cloud.', 'webview.', 'fold.', 'voiceover.', 'fs.', 'screen.record', 'screen.stream')))
        for operation in ('apps.install', 'apps.clear', 'apps.uninstall'):
            self.assertNotIn(operation, FIELDS)

    def test_physical_devices_are_rejected_before_backend_creation(self):
        for identifier in ('ios:phone', 'android:usb-phone'):
            with self.assertRaises(QAError): get_backend(identifier)

    @patch('app_pilot.android.Backend.discover')
    def test_discovery_only_lists_running_emulators(self, discover_android):
        discover_android.return_value = [
            {'id': 'android:emulator-5554', 'kind': 'emulator', 'state': 'device'},
            {'id': 'android:phone', 'kind': 'device', 'state': 'device'},
            {'id': 'android:emulator-5556', 'kind': 'emulator', 'state': 'offline'},
        ]
        self.assertEqual([d['id'] for d in discover('android')['devices']], ['android:emulator-5554'])

    def test_missing_app_requests_developer_install_without_launching(self):
        from unittest.mock import Mock
        backend = Mock(); backend.execute.return_value = {'packages': ['org.other.app']}
        with patch('app_pilot.archive.cli.get_backend', return_value=backend), patch('app_pilot.archive.cli.emit') as emit:
            status = main(['check-app', '--device', 'android:emulator-5554', '--app', 'org.qa.app'])
        self.assertEqual(status, 2)
        self.assertEqual(emit.call_args.args[0]['error']['code'], 'app_not_installed')
        backend.execute.assert_called_once_with('apps.list', {})

    def test_installed_build_is_only_inspected_on_both_platforms(self):
        from unittest.mock import Mock
        inventories = [('android:emulator-5554', {'apps': [{'id': 'org.qa.app'}]}),
                       ('ios-sim:fixture', {'apps': {'org.qa.app': {'CFBundleVersion': '7'}}})]
        for device, inventory in inventories:
            with self.subTest(device=device):
                backend = Mock(); backend.execute.return_value = inventory
                with patch('app_pilot.archive.cli.get_backend', return_value=backend), patch('app_pilot.archive.cli.emit') as emit:
                    status = main(['check-app', '--device', device, '--app', 'org.qa.app'])
                self.assertEqual(status, 0)
                self.assertTrue(emit.call_args.args[0]['result']['installed'])
                backend.execute.assert_called_once_with('apps.list', {})

    @patch('app_pilot.ios.discover')
    def test_ios_discovery_does_not_probe_physical_devices(self, discover_ios):
        discover_ios.return_value = [{'id': 'ios-sim:one', 'kind': 'simulator', 'state': 'Booted'},
                                     {'id': 'ios-sim:two', 'kind': 'simulator', 'state': 'Shutdown'}]
        self.assertEqual([d['id'] for d in discover('ios')['devices']], ['ios-sim:one'])
        discover_ios.assert_called_once_with(include_physical=False)
