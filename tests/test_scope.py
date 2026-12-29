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


class ConnectedAndroidTests(unittest.TestCase):
    @patch('app_pilot.android.run')
    def test_phone_selection_and_serial_routing(self, run):
        from app_pilot import devices
        from tempfile import TemporaryDirectory
        run.return_value = """List of devices attached
emulator-5554 device
ABC123 device usb:1 model:Test_Phone
DEF456 unauthorized usb:2
GHI789 offline usb:3
PLAIN123 device model:Phone transport_id:4
EMPTY123 device usb: model:Phone
ALIAS device product:usb:4
DUP device usb:5
DUP device transport_id:6
192.168.1.5:5555 device
adb-ABC-x._adb-tls-connect._tcp device
"""
        self.assertEqual([d['id'] for d in devices.discover('android')['devices']], ['android:emulator-5554'])
        phones = devices.discover('android-phone')['devices']
        self.assertEqual([d['id'] for d in phones], ['android:ABC123'])
        with TemporaryDirectory() as tmp, patch.object(devices, 'state_root', return_value=Path(tmp)):
            phone = devices.get_backend(phones[0]['id'], android_phone=True)
            phone.adb('shell', 'input', 'tap', 20, 30)
            run.assert_called_with(['adb', '-s', 'ABC123', 'shell', 'input', 'tap', '20', '30'])

    @patch('app_pilot.android.run')
    def test_phone_rechecked_before_session_start(self, run):
        from app_pilot import devices
        run.side_effect = ['List of devices attached\nABC device usb:1-2.3 transport_id:7\n',
                           'List of devices attached\nABC device transport_id:8\n']
        selected, = devices.discover('android-phone')['devices']
        with self.assertRaises(QAError) as error:
            devices.get_backend(selected['id'], android_phone=True)
        self.assertEqual(error.exception.code, 'invalid_device')
        self.assertEqual([c.args[0] for c in run.call_args_list], [['adb','devices','-l']]*2)

    @patch('app_pilot.android.run')
    def test_phone_discovery_failure_is_not_empty_success(self, run):
        from app_pilot import devices
        run.side_effect = QAError('timeout', 'ADB unavailable')
        result = devices.discover('android-phone')
        self.assertEqual(result['devices'], [])
        self.assertEqual(result['errors'][0]['code'], 'timeout')
