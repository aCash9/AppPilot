"""Release boundaries: invalid input must fail before touching a device."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills/app-pilot/toolkit'))
from app_pilot.core import QAError, validate_request
from app_pilot.archive.cli import get_backend
from app_pilot.android import Backend
from app_pilot.observation import observe

class ReleaseSafetyTests(unittest.TestCase):
    def test_simulator_aliases_are_rejected(self):
        for device in ('ios-sim:booted','ios-sim:fixture','ios-sim:iPhone'):
            with self.assertRaises(QAError): get_backend(device)

    def test_boolean_custom_scheme_permission_is_strict(self):
        with self.assertRaises(QAError): validate_request('open_url', {'url':'custom://pay', 'allow_custom_scheme':'false'})

    def test_gesture_aliases_normalize_for_native_interpreter(self):
        args={'actions':[{'action':'down','pointer_id':1,'x':1,'y':1},{'action':'pause','duration_ms':5},{'action':'up','pointer_id':1}]}
        validate_request('ui.gesture',args)
        self.assertEqual(args['actions'][0]['type'],'down')
        self.assertEqual(args['actions'][0]['pointer'],1)
        self.assertEqual(args['actions'][1]['type'],'wait')

    def test_text_ref_is_not_silently_ignored(self):
        with tempfile.TemporaryDirectory() as directory, patch('app_pilot.android.run') as run:
            with self.assertRaises(QAError): Backend('emulator-5554',directory).execute('input.text',{'text':'hello','ref':'unknown'})
            run.assert_not_called()

    def test_helper_install_refuses_unrelated_apk(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); apk=root/'customer.apk'; apk.write_bytes(b'fixture')
            tool=root/'sdk/build-tools/35.0.0/aapt2'; tool.parent.mkdir(parents=True); tool.touch()
            with patch.dict('os.environ',{'ANDROID_HOME':str(root/'sdk')}), patch('app_pilot.android.run',return_value="package: name='com.customer.app' versionCode='1'") as run:
                with self.assertRaises(QAError): Backend('emulator-5554',root/'state').execute('helper.install',{'path':str(apk)})
            self.assertEqual(run.call_count,1)
            self.assertIn('aapt2',str(run.call_args.args[0][0]))

    def test_none_is_not_literal_ui_text(self):
        result=observe({'elements':[{'value':None,'hittable':True}]},{'text':'None'})
        self.assertEqual(result['match_count'],0)

    def test_removed_backend_operations_fail_before_device_contact(self):
        from app_pilot.ios import Backend as IOS
        with tempfile.TemporaryDirectory() as directory:
            for backend in (Backend('emulator-5554', directory), IOS('SIM', Path(directory))):
                with patch('app_pilot.android.run') as android, patch('app_pilot.ios.run') as ios:
                    for op in ('apps.install','apps.clear','apps.uninstall','screen.record','fs.pull','fold.set'):
                        with self.assertRaises(QAError): backend.execute(op,{})
                    android.assert_not_called(); ios.assert_not_called()

    def test_android_child_visibility_and_unique_dump_cleanup(self):
        xml='<hierarchy><node><node text="Saved" /></node></hierarchy>'
        with tempfile.TemporaryDirectory() as directory, patch('app_pilot.android.run', return_value=xml) as run:
            result=Backend('emulator-5554',directory).execute('ui.tree',{})
            self.assertNotIn('visible', result['elements'][0])
            self.assertTrue(observe(result, {'text':'Saved'})['visible'])
            self.assertIn('rm -f /data/local/tmp/app-pilot-window-',run.call_args.args[0][-1])

    def test_host_paths_are_external_and_overrideable(self):
        from app_pilot.paths import runtime_root, state_root
        with patch.dict('os.environ',{'APP_PILOT_HOME':'/tmp/app-pilot-isolated','APP_PILOT_STATE_DIR':'/tmp/app-pilot-state'}):
            self.assertEqual(runtime_root(),Path('/tmp/app-pilot-isolated'))
            self.assertEqual(state_root(),Path('/tmp/app-pilot-state'))

    def test_report_escapes_html_and_keeps_zero(self):
        from app_pilot.reporting import generate_report
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); (root/'steps.json').write_text(json.dumps({'steps':[{'name':'<script>','actual':0}]}))
            generate_report(root/'steps.json',root/'report.md','Feature')
            text=(root/'report.md').read_text()
            self.assertIn('&lt;script&gt;',text); self.assertIn('| 0 |',text)

    def test_android_fill_submit_is_not_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            backend=Backend('emulator-5554',directory)
            with patch.object(backend,'_native',return_value={'operation':'input.fill'}), patch.object(backend,'shell') as shell:
                backend.execute('input.fill',{'text':'123','submit':True})
                shell.assert_called_once_with('input','keyevent','KEYCODE_ENTER')

    def test_ios_png_capture_preserves_destination_created_during_capture(self):
        from app_pilot.ios import Backend as IOS
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); destination=root/'shot.png'; backend=IOS('SIM',root)
            def capture(*args):
                Path(args[-1]).write_bytes(b'\x89PNG\r\n\x1a\nfixture')
                destination.write_bytes(b'appeared concurrently')
            with patch.object(backend,'sim',side_effect=capture):
                with self.assertRaises(QAError): backend.execute('screen.screenshot',{'path':str(destination)})
            self.assertEqual(destination.read_bytes(),b'appeared concurrently')
