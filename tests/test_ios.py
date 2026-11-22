import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/app-pilot/toolkit"))
from app_pilot.ios import Backend, discover
from app_pilot.core import QAError


class IOSTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = Backend('SIM-ID', Path(self.tmp.name))

    @patch.object(Backend, 'native')
    def test_ios_wait_dispatches_once_and_checks_returned_evidence(self, native):
        from app_pilot.observation import wait_for
        native.return_value = {'scope': 'viewport', 'attempts': 3, 'elements': [
            {'identifier': 'ready', 'in_viewport': True, 'hittable': True}]}
        args = {'identifier': 'ready'}
        observed = wait_for(self.backend, args, app='dev.example', timeout=12, interval=.5)
        self.assertEqual(observed['attempts'], 3)
        native.assert_called_once_with('ui.wait', dict(args, app='dev.example', mode='visible', timeout=12, interval=.5))
        native.return_value = {'scope': 'viewport', 'attempts': 1, 'elements': [],
                               'inspection_complete': False, 'truncated': True}
        with self.assertRaises(QAError):
            wait_for(self.backend, args, app='dev.example', mode='absent')

    @patch('app_pilot.ios.run')
    def test_sim_lifecycle_does_not_invoke_shell(self, run):
        run.return_value = 'app: 123'
        self.backend.execute('apps.launch', {'app': 'org.example.qa'})
        run.assert_called_once_with(['xcrun', 'simctl', 'launch', 'SIM-ID', 'org.example.qa'])


    @patch('app_pilot.ios.run')
    def test_invalid_location_never_calls_device(self, run):
        with self.assertRaises(QAError):
            self.backend.execute('location.set', {'latitude': 91, 'longitude': 0})
        run.assert_not_called()

    @patch.dict('os.environ', {}, clear=True)
    def test_ui_needs_native_build(self):
        with self.assertRaises(QAError) as error:
            self.backend.execute('ui.tap', {'app': 'org.example.qa', 'x': 10, 'y': 20})
        self.assertEqual(error.exception.code, 'setup_required')

    @patch('app_pilot.ios.run')
    def test_discovery_preserves_platform_and_kind(self, run):
        run.side_effect = [json.dumps({'devices': {'runtime': [{'udid': 'A', 'name': 'Phone', 'state': 'Booted'}]}}), json.dumps({'result': {'devices': [{'identifier': 'B', 'deviceProperties': {'name': 'Real phone'}, 'connectionProperties': {'tunnelState': 'connected'}}]}})]
        results = discover()
        self.assertEqual([d['id'] for d in results], ['ios-sim:A'])
        self.assertEqual([d['kind'] for d in results], ['simulator'])


    @patch('app_pilot.ios.run')
    def test_host_crashes_are_not_misrepresented_as_simulator_crashes(self, run):
        with self.assertRaises(QAError):
            self.backend.execute('crashes.get', {'id': '/etc/passwd'})
        run.assert_not_called()

    @patch('app_pilot.ios.run')
    def test_native_payload_preserves_unicode_and_testroot_and_removes_temp(self, run):
        import base64
        import os
        import plistlib
        source = Path(self.tmp.name) / 'built.xctestrun'
        source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': '__TESTROOT__/Tests.xctest'}}))
        copied = []
        def invoke(argv, timeout, **kwargs):
            self.assertEqual(argv[argv.index('-destination') + 1], 'platform=iOS Simulator,id=SIM-ID')
            self.assertEqual(argv[argv.index('-destination-timeout') + 1], '30')
            config_path = Path(argv[argv.index('-xctestrun') + 1])
            copied.append(config_path)
            self.assertEqual(config_path.parent, source.parent.resolve())
            payload = plistlib.loads(config_path.read_bytes())['Tests']['EnvironmentVariables']['APP_PILOT_REQUEST']
            decoded = json.loads(base64.b64decode(payload))
            self.assertEqual(decoded['args']['text'], 'café 日本語')
            return 'APP_PILOT_RESULT:' + base64.b64encode(b'{"performed":"input.text"}').decode()
        run.side_effect = invoke
        with patch.dict(os.environ, {'APP_PILOT_XCTESTRUN': str(source)}):
            result = self.backend.execute('input.text', {'app': 'org.example.qa', 'text': 'café 日本語'})
        self.assertEqual(result['performed'], 'input.text')
        self.assertTrue(source.is_file())
        self.assertFalse(copied[0].exists())


    @patch('app_pilot.ios.run')
    def test_discovery_errors_are_not_successful_empty_inventory(self, run):
        run.side_effect = QAError('command_failed', 'xcrun exited unsuccessfully', {'stderr': 'CoreSimulatorService connection refused'})
        with self.assertRaises(QAError) as error:
            discover()
        self.assertEqual(error.exception.code, 'discovery_failed')
        self.assertIn('host simulator access', error.exception.details['next_step'])
        self.assertIn('connection refused', error.exception.details['stderr'])


    @patch('app_pilot.ios.run')
    def test_capture_refuses_overwrite_before_device_call(self, run):
        path = Path(self.tmp.name) / 'proof.png'
        path.write_bytes(b'existing')
        with self.assertRaises(QAError):
            self.backend.execute('screen.screenshot', {'path': str(path)})
        self.assertEqual(path.read_bytes(), b'existing')
        run.assert_not_called()

    @patch('app_pilot.ios.run')
    def test_capture_rejects_wrong_extension(self, run):
        for op, suffix in [('screen.screenshot', 'mp4'), ('screen.record', 'png')]:
            with self.assertRaises(QAError):
                self.backend.execute(op, {'path': str(Path(self.tmp.name) / ('proof.' + suffix))})
        run.assert_not_called()


    @patch('app_pilot.ios.run')
    def test_invalid_screenshot_transforms_fail_before_capture(self, run):
        for transform in ({'scale': 2}, {'clip': [-1, 2, 3, 4]}, {'format': 'webp'}):
            with self.assertRaises(QAError) as error:
                self.backend.execute('screen.screenshot', dict(path=str(Path(self.tmp.name) / 'never.png'), **transform))
            self.assertEqual(error.exception.code, 'invalid_argument')
        run.assert_not_called()



    @patch('app_pilot.ios.Path.home')
    def test_crash_reports_are_scoped_by_simulator_uuid(self, home):
        device = '915F2D80-8371-4EDD-A314-AD3D7BAECD75'
        root = Path(self.tmp.name)
        home.return_value = root
        reports = root / 'Library/Logs/DiagnosticReports'
        reports.mkdir(parents=True)
        (reports / 'ours.ips').write_text('{"simulator":"' + device + '"}')
        (reports / 'other.ips').write_text('{"simulator":"different-device"}')
        backend = Backend(device, root)
        result = backend.execute('crashes.list', {})
        self.assertEqual([item['name'] for item in result['crashes']], ['ours.ips'])
        with self.assertRaises(QAError):
            backend.execute('crashes.get', {'id': str(reports / 'other.ips')})

    @patch('app_pilot.ios.run')
    def test_native_failure_extracts_explicit_driver_error_from_failed_test(self, run):
        import base64
        import os
        import plistlib
        source = Path(self.tmp.name) / 'built.xctestrun'
        source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': '__TESTROOT__/Tests.xctest'}}))
        marker = base64.b64encode(b'{"error":"Stale ref","code":"driver_error"}').decode()
        run.side_effect = QAError('command_failed', 'test failed', {'stdout': 'APP_PILOT_RESULT:' + marker})
        with patch.dict(os.environ, {'APP_PILOT_XCTESTRUN': str(source)}), self.assertRaises(QAError) as error:
            self.backend.execute('ui.tap', {'app': 'org.example.qa', 'ref': 'stale'})
        self.assertEqual(error.exception.code, 'driver_error')
        self.assertEqual(error.exception.message, 'Stale ref')

    @patch('app_pilot.ios.run')
    def test_native_never_turns_failed_test_with_success_marker_into_success(self, run):
        import base64
        import os
        import plistlib
        source = Path(self.tmp.name) / 'built.xctestrun'
        source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': '__TESTROOT__/Tests.xctest'}}))
        marker = base64.b64encode(b'{"performed":"ui.tap"}').decode()
        run.side_effect = QAError('command_failed', 'test failed after marker', {'stdout': 'APP_PILOT_RESULT:' + marker})
        with patch.dict(os.environ, {'APP_PILOT_XCTESTRUN': str(source)}), self.assertRaises(QAError) as error:
            self.backend.execute('ui.tap', {'app': 'org.example.qa', 'x': 1, 'y': 1})
        self.assertEqual(error.exception.code, 'command_failed')

    @patch('app_pilot.ios.run')
    def test_simulator_openstep_app_list_uses_system_plist_converter(self, run):
        run.side_effect = ['{ "org.apppilot.host" = {CFBundleName = QAHost;}; }', '{"org.apppilot.host":{"CFBundleName":"QAHost"}}']
        result = self.backend.execute('apps.list', {})
        self.assertIn('org.apppilot.host', result['apps'])
        converter = run.call_args.args[0]
        self.assertEqual(converter[:5], ['plutil', '-convert', 'json', '-o', '-'])
        self.assertFalse(Path(converter[-1]).exists())

    @patch.object(Backend, 'native')
    def test_transformed_screenshot_saves_exclusive_artifact_without_exposing_base64(self, native):
        import base64
        png = b'\x89PNG\r\n\x1a\nfixture'
        native.return_value = {'data_base64': base64.b64encode(png).decode(), 'width': 100, 'height': 200, 'format': 'png'}
        path = Path(self.tmp.name) / 'scaled.png'
        result = self.backend.execute('screen.screenshot', {'path': str(path), 'clip': '0,10,100,200', 'scale': 0.5})
        self.assertEqual(path.read_bytes(), png)
        self.assertNotIn('data_base64', result)
        self.assertEqual(native.call_args.args[1]['clip'], [0, 10, 100, 200])
        with self.assertRaises(QAError):
            self.backend.execute('screen.screenshot', {'path': str(path), 'scale': 0.5})
        self.assertEqual(native.call_count, 1)

    @patch.object(Backend, 'native')
    def test_jpeg_screenshot_rejects_bad_quality_and_wrong_payload(self, native):
        import base64
        native.return_value = {'data_base64': base64.b64encode(b'not an image').decode()}
        path = Path(self.tmp.name) / 'screen.jpg'
        with self.assertRaises(QAError):
            self.backend.execute('screen.screenshot', {'path': str(path), 'format': 'jpeg', 'quality': 0})
        native.assert_not_called()
        with self.assertRaises(QAError):
            self.backend.execute('screen.screenshot', {'path': str(path), 'format': 'jpeg', 'quality': 85})
        self.assertFalse(path.exists())

    @patch('app_pilot.ios.run')
    def test_ref_hint_cache_is_scoped_to_requested_app(self, run):
        import base64
        import os
        import plistlib
        source = Path(self.tmp.name) / 'built.xctestrun'
        source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': '__TESTROOT__/Tests.xctest'}}))
        captured = []
        def invoke(argv, timeout, **kwargs):
            config_path = Path(argv[argv.index('-xctestrun') + 1])
            encoded = plistlib.loads(config_path.read_bytes())['Tests']['EnvironmentVariables']['APP_PILOT_REQUEST']
            request = json.loads(base64.b64decode(encoded))
            captured.append(request['args'])
            result = {'elements': [{'ref': 'qa:test', 'identifier': 'qa.tap', 'label': 'Tap counter'}]} if request['op'] == 'ui.tree' else {'performed': request['op']}
            return 'APP_PILOT_RESULT:' + base64.b64encode(json.dumps(result).encode()).decode()
        run.side_effect = invoke
        with patch.dict(os.environ, {'APP_PILOT_XCTESTRUN': str(source)}):
            self.backend.execute('ui.tree', {'app': 'dev.apppilot.fixture'})
            self.backend.execute('ui.tap', {'app': 'dev.apppilot.fixture', 'ref': 'qa:test'})
            self.backend.execute('ui.tap', {'app': 'another.app', 'ref': 'qa:test'})
        self.assertEqual(captured[1]['ref_identifier'], 'qa.tap')
        self.assertEqual(captured[1]['ref_label'], 'Tap counter')
        self.assertNotIn('ref_identifier', captured[2])

    @patch('app_pilot.ios.run')
    def test_native_journey_preflights_all_delay_bounds_before_test_execution(self, run):
        import os
        import plistlib
        source = Path(self.tmp.name) / 'built.xctestrun'
        source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': '__TESTROOT__/Tests.xctest'}}))
        steps = [{'op': 'input.button', 'args': {'button': 'home'}, 'delay_ms': 10000}] * 7
        with patch.dict(os.environ, {'APP_PILOT_XCTESTRUN': str(source)}), self.assertRaises(QAError):
            self.backend.native('journey', {'steps': steps})
        run.assert_not_called()

    @patch('app_pilot.ios.run')
    def test_native_journey_encodes_top_level_steps(self, run):
        import base64
        import os
        import plistlib
        source = Path(self.tmp.name) / 'built.xctestrun'
        source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': '__TESTROOT__/Tests.xctest'}}))
        def invoke(argv, timeout, **kwargs):
            path = Path(argv[argv.index('-xctestrun') + 1])
            encoded = plistlib.loads(path.read_bytes())['Tests']['EnvironmentVariables']['APP_PILOT_REQUEST']
            request = json.loads(base64.b64decode(encoded))
            self.assertEqual(request['steps'][0]['op'], 'input.button')
            self.assertEqual(request['args'], {})
            return 'APP_PILOT_RESULT:' + base64.b64encode(b'{"completed":1,"results":[]}').decode()
        run.side_effect = invoke
        with patch.dict(os.environ, {'APP_PILOT_XCTESTRUN': str(source)}):
            result = self.backend.native('journey', {'steps': [{'op': 'input.button', 'args': {'button': 'home'}, 'delay_ms': 0}]})
        self.assertEqual(result['completed'], 1)

    @patch('app_pilot.ios.run')
    def test_action_and_screen_share_one_runner_and_cache_observed_refs(self, run):
        import base64
        import plistlib
        source = Path(self.tmp.name) / 'built.xctestrun'
        source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': '__TESTROOT__/Tests.xctest'}}))
        self.backend.xctestrun = str(source)
        def invoke(argv, **kwargs):
            config = plistlib.loads(Path(argv[argv.index('-xctestrun') + 1]).read_bytes())
            payload = config['Tests']['EnvironmentVariables']['APP_PILOT_REQUEST']
            steps = json.loads(base64.b64decode(payload))['steps']
            self.assertEqual([step['op'] for step in steps], ['ui.tap', 'ui.screen'])
            self.assertIn('snapshot', kwargs['phase_timeouts'])
            results = [dict(op='ui.tap', result={'performed': 'ui.tap'}),
                       dict(op='ui.screen', result={'elements': [{'ref': 'fresh', 'type': 9}]})]
            return 'APP_PILOT_RESULT:' + base64.b64encode(json.dumps(dict(completed=2, results=results)).encode()).decode()
        run.side_effect = invoke
        args = {'app': 'dev.example', 'x': 5, 'y': 10}
        result = self.backend.native('ui.tap', args, then_screen=True)
        self.assertEqual(result['screen']['tree_status'], 'available')
        cache = next((self.backend.state_dir / 'ios-refs').glob('*.json'))
        self.assertIn('fresh', json.loads(cache.read_text())['refs'])
        run.assert_called_once()

    @patch.object(Backend, 'native')
    @patch('app_pilot.ios.run')
    def test_global_foreground_discovery_uses_inventory_without_activating_apps(self, run, native):
        import plistlib
        run.return_value = plistlib.dumps({'com.apple.Preferences': {}, 'org.apppilot.tests.xctrunner': {}, 'dev.apppilot.fixture': {}}).decode()
        native.return_value = {'app': 'dev.apppilot.fixture', 'activated_requested_app': False}
        result = self.backend.execute('apps.foreground', {})
        self.assertEqual(native.call_args.args[1]['candidate_apps'], ['com.apple.Preferences', 'dev.apppilot.fixture'])
        self.assertFalse(result['activated_requested_app'])
        self.assertEqual(run.call_args.args[0][2], 'listapps')

    @patch.object(Backend, 'native')
    def test_global_screen_size_requires_no_app_argument(self, native):
        native.return_value = {'width': 402, 'height': 874, 'scale': 3}
        result = self.backend.execute('screen.size', {})
        native.assert_called_once_with('screen.size', {})
        self.assertEqual(result['width'], 402)

    @patch('app_pilot.ios.run')
    def test_explicit_xctestrun_environment_overrides_saved_backend_config(self, run):
        import base64
        import os
        import plistlib
        source = Path(self.tmp.name) / 'configured.xctestrun'
        source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': '__TESTROOT__/Tests.xctest'}}))
        self.backend.xctestrun = Path(self.tmp.name) / 'missing-saved-config.xctestrun'
        run.return_value = 'APP_PILOT_RESULT:' + base64.b64encode(b'{"performed":"input.text"}').decode()
        with patch.dict(os.environ, {'APP_PILOT_XCTESTRUN': str(source)}):
            result = self.backend.execute('input.text', {'app': 'dev.apppilot.fixture', 'text': 'hello'})
        self.assertEqual(result['performed'], 'input.text')


class InspectionWatchdogTests(unittest.TestCase):
    @patch('app_pilot.ios.run')
    def test_inspection_timeout_keeps_phase_and_never_retries(self, run):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); source=root/'run.xctestrun'
            import plistlib
            source.write_bytes(plistlib.dumps({'Tests':{'TestBundlePath':'Tests.xctest'}}))
            backend=Backend('SIM',root); backend.xctestrun=source
            run.side_effect=QAError('timeout','stuck',{'phase':'snapshot','native_progress':['APP_PILOT_PHASE:snapshot']})
            with self.assertRaises(QAError) as failure:
                backend.native('ui.screen',{'app':'org.qa','identifier':'save'})
            self.assertEqual(failure.exception.code,'inspection_timeout')
            self.assertEqual(failure.exception.details['phase'],'snapshot')
            self.assertIn('snapshot',run.call_args.kwargs['phase_timeouts'])
            self.assertEqual(run.call_count,1)
            self.assertEqual(list(root.glob('*.xctestrun')),[source])

    @patch('app_pilot.ios.run')
    def test_complete_zero_match_inspection_is_available_not_driver_failure(self, run):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); source=root/'run.xctestrun'
            import plistlib, base64
            source.write_bytes(plistlib.dumps({'Tests':{'TestBundlePath':'Tests.xctest'}}))
            backend=Backend('SIM',root); backend.xctestrun=source
            run.return_value='APP_PILOT_RESULT:'+base64.b64encode(json.dumps({'scope':'viewport','inspection_complete':True,'inspected_count':3,'elements':[]}).encode()).decode()
            result=backend.native('ui.screen',{'app':'org.qa','identifier':'missing'})
            self.assertEqual(result['tree_status'],'available')
