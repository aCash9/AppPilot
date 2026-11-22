import sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.android import Backend
from app_pilot.core import QAError

TREE = '<hierarchy><node text="Go" resource-id="app:id/go" bounds="[10,20][110,60]" clickable="true" /></hierarchy>'

class AndroidTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = Backend('android:serial', Path(self.tmp.name))

    @patch('app_pilot.android.run')
    def test_screen_hides_clipped_nodes_and_refreshes_after_scroll(self, run):
        run.return_value = ('<hierarchy><node bounds="[0,0][200,200]">'
                            '<node text="Go" bounds="[10,20][110,60]" clickable="true" />'
                            '<node text="Next" bounds="[10,200][110,200]" />'
                            '</node></hierarchy>')
        screen = self.backend.execute('ui.screen', {})
        self.assertEqual([node['text'] for node in screen['elements']], ['Go'])
        self.assertNotIn('xml', screen)
        self.backend.execute('ui.tap', {'ref': screen['elements'][0]['ref']})
        self.assertEqual(run.call_args.args[0][-1], 'input tap 60 40')
        self.backend.execute('ui.swipe', {'x1': 100, 'y1': 175, 'x2': 100, 'y2': 50})
        run.return_value = run.return_value.replace('[10,200][110,200]', '[10,120][110,160]')
        screen = self.backend.execute('ui.screen', {})
        self.assertEqual([node['text'] for node in screen['elements']], ['Go', 'Next'])

    @patch('app_pilot.android.run')
    def test_discovery_preserves_unauthorized(self, run):
        run.return_value = 'List of devices attached\none device product:a model:Pixel_7 device:a\ntwo unauthorized\n'
        devices = Backend.discover()
        self.assertEqual(devices[0]['id'], 'android:one')
        self.assertEqual(devices[1]['state'], 'unauthorized')

    @patch('app_pilot.android.run')
    def test_text_is_shell_quoted_and_non_ascii_rejected_explicitly(self, run):
        run.return_value = ''
        self.backend.execute('input.text', {'text': "x'; echo BAD"})
        self.assertIn("'", run.call_args.args[0][-1])
        with self.assertRaises(QAError):
            self.backend.execute('input.text', {'text': 'हिन्दी'})

    @patch('app_pilot.android.run')
    def test_ref_rejects_changed_tree_before_tap(self, run):
        run.return_value = TREE
        tree = self.backend.execute('ui.tree', {})
        ref = tree['elements'][0]['ref']
        run.return_value = TREE.replace('Go', 'Stop')
        with self.assertRaises(QAError):
            self.backend.execute('ui.tap', {'ref': ref})
        self.assertFalse(any('input tap' in str(c) for c in run.call_args_list))

    @patch('app_pilot.android.run')
    def test_ref_taps_center(self, run):
        run.return_value = TREE
        ref = self.backend.execute('ui.tree', {})['elements'][0]['ref']
        self.backend.execute('ui.tap', {'ref': ref})
        self.assertEqual(run.call_args.args[0][-1], 'input tap 60 40')

    @patch('app_pilot.android.run')
    def test_customer_app_install_is_not_exposed(self, run):
        run.return_value = 'Failure [INSTALL_FAILED_INVALID_APK]'
        apk = Path(self.tmp.name)/'bad.apk'
        apk.write_bytes(b'bad')
        with self.assertRaises(QAError):
            self.backend.execute('apps.install', {'path': str(apk)})
        run.assert_not_called()


    @patch('app_pilot.android.run')
    def test_screenshot_validates_png(self, run):
        run.return_value = b'not png'
        with self.assertRaises(QAError):
            self.backend.execute('screen.screenshot', {'path': str(Path(self.tmp.name)/'shot.png')})


class AndroidRecordingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = Backend('serial', Path(self.tmp.name))


    @patch('app_pilot.android.run')
    def test_screenshot_never_overwrites_existing_evidence(self, run):
        path = Path(self.tmp.name) / 'shot.png'
        path.write_bytes(b'original')
        run.return_value = b'\x89PNG\r\n\x1a\nbytes'
        with self.assertRaises(QAError):
            self.backend.execute('screen.screenshot', {'path': str(path)})
        self.assertEqual(path.read_bytes(), b'original')
        run.assert_not_called()

    @patch('app_pilot.android.run')
    def test_directional_swipe_uses_display_bounds(self, run):
        run.side_effect = ['Physical size: 1000x2000', 'SurfaceOrientation: 0', '']
        self.backend.execute('ui.swipe', {'direction': 'up', 'distance': 400})
        self.assertEqual(run.call_args.args[0][-1], 'input swipe 500 1200 500 800 350')

class NativeHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = Backend('serial', Path(self.tmp.name))

    @patch('app_pilot.android.run')
    def test_unicode_uses_base64_payload_without_shell_mangling(self, run):
        import base64
        run.side_effect = ['package:/data/app/helper/base.apk', 'INSTRUMENTATION_RESULT: data=\nINSTRUMENTATION_RESULT: qa_status=ok\nINSTRUMENTATION_CODE: 0']
        self.backend.execute('input.text', {'text': 'हैलो 🌍'})
        command = run.call_args.args[0][-1]
        self.assertIn(base64.b64encode('हैलो 🌍'.encode()).decode(), command)
        self.assertIn('dev.apppilot.helper/.QAInstrumentation', command)

    @patch('app_pilot.android.run')
    def test_helper_error_is_not_reported_as_success(self, run):
        run.side_effect = ['package:/data/app/helper/base.apk', 'INSTRUMENTATION_RESULT: qa_status=error\nINSTRUMENTATION_RESULT: qa_error=IllegalStateException\nINSTRUMENTATION_CODE: 0']
        with self.assertRaises(QAError):
            self.backend.execute('input.text', {'text': '🌍'})

    @patch('app_pilot.android.run')
    def test_clipboard_decodes_helper_payload(self, run):
        run.side_effect = ['package:/data/app/helper/base.apk', 'INSTRUMENTATION_RESULT: data=8J+MjQ==\nINSTRUMENTATION_RESULT: qa_status=ok\nINSTRUMENTATION_CODE: 0']
        self.assertEqual(self.backend.execute('clipboard.get', {})['text'], '🌍')

class AndroidDisplayTests(unittest.TestCase):
    @patch('app_pilot.android.run')
    def test_size_accounts_for_rotated_display(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            run.side_effect = ['Physical size: 1080x2400', 'SurfaceOrientation: 1']
            size = Backend('serial', Path(tmp)).execute('screen.size', {})
            self.assertEqual((size['width'], size['height']), (2400, 1080))

class AndroidParityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = Backend('emulator-5554', Path(self.tmp.name))

    @patch('app_pilot.android.run')
    def test_location_clear_is_explicit_zero_fix_not_real_gps(self, run):
        run.return_value = 'OK'
        result = self.backend.execute('location.clear', {})
        self.assertIn('zero', result['note'])
        self.assertEqual(run.call_args.args[0][-4:], ['geo', 'fix', '0', '0'])



    @patch('app_pilot.android.run')
    def test_double_tap_requires_timed_native_path(self, run):
        run.side_effect = ['package:/data/app/helper.apk', 'INSTRUMENTATION_RESULT: data=\nINSTRUMENTATION_RESULT: qa_status=ok']
        self.backend.execute('ui.double_tap', {'x': 10, 'y': 20})
        self.assertIn('ui.double_tap', run.call_args.args[0][-1])
        self.assertNotIn('input tap', run.call_args.args[0][-1])


class AndroidTransformTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = Backend('serial', Path(self.tmp.name))

    @patch('app_pilot.android.run')
    def test_jpeg_native_artifact_roundtrip_and_cleanup(self, run):
        path = Path(self.tmp.name) / 'crop.jpg'
        run.side_effect = ['package:/data/helper.apk', 'INSTRUMENTATION_RESULT: data=qa-123abc.jpeg\nINSTRUMENTATION_RESULT: qa_status=ok', b'\xff\xd8\xfffixture', '']
        result = self.backend.execute('screen.screenshot', {'path': str(path), 'format': 'jpeg', 'crop': {'x': 1, 'y': 2, 'width': 10, 'height': 20}, 'scale': 0.5})
        self.assertEqual(Path(result['path']).read_bytes(), b'\xff\xd8\xfffixture')
        self.assertIn('rm -f files/qa-123abc.jpeg', run.call_args.args[0][-1])

    @patch('app_pilot.android.run')
    def test_pinch_uses_native_multitouch(self, run):
        run.side_effect = ['package:/data/helper.apk', 'INSTRUMENTATION_RESULT: data=\nINSTRUMENTATION_RESULT: qa_status=ok']
        self.backend.execute('ui.pinch', {'x': 500, 'y': 700, 'direction': 'out', 'distance': 100})
        self.assertIn('ui.pinch', run.call_args.args[0][-1])

    @patch('app_pilot.android.run')
    def test_drag_refs_resolve_before_native_hold(self, run):
        run.return_value = TREE
        tree = self.backend.execute('ui.tree', {})
        ref = tree['elements'][0]['ref']
        run.side_effect = [TREE, TREE, TREE, TREE, TREE, TREE, 'package:/data/helper.apk', 'INSTRUMENTATION_RESULT: data=\nINSTRUMENTATION_RESULT: qa_status=ok']
        self.backend.execute('ui.drag', {'from_ref': ref, 'to_ref': ref, 'hold_ms': 500})
        self.assertIn('ui.drag', run.call_args.args[0][-1])


class AndroidOptionTests(unittest.TestCase):
    @patch('app_pilot.android.run')
    def test_unsupported_launch_options_fail_before_launch(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(QAError):
                Backend('serial', Path(tmp)).execute('apps.launch', {'app': 'dev.example.app', 'env': {'MODE':'test'}})
        run.assert_not_called()

    @patch('app_pilot.android.run')
    def test_log_filters_are_never_silently_ignored(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(QAError):
                Backend('serial', Path(tmp)).execute('logs.get', {'filters': ['subsystem=demo']})
        run.assert_not_called()

class AndroidKeyboardTests(unittest.TestCase):
    @patch('app_pilot.android.run')
    def test_hide_checks_visibility_and_uses_back_only_when_shown(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            run.side_effect = ['mInputShown=true', '', 'mInputShown=false']
            result = Backend('serial', Path(tmp)).execute('keyboard.hide', {})
        self.assertFalse(result['visible'])
        self.assertIn('input keyevent KEYCODE_BACK', str(run.call_args_list))

class AndroidArtifactPathTests(unittest.TestCase):
    @patch('app_pilot.android.run')
    def test_screenshot_refuses_dangling_symlink(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'shot.png'
            target = Path(tmp) / 'target.png'
            path.symlink_to(target)
            run.return_value = b'\x89PNG\r\n\x1a\nfixture'
            with self.assertRaises(QAError):
                Backend('serial', Path(tmp)).execute('screen.screenshot', {'path': str(path)})
            self.assertFalse(target.exists())
        run.assert_not_called()


class AndroidLaunchAndLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = Backend('serial', Path(self.tmp.name))

    @patch('app_pilot.android.run')
    def test_locale_and_unicode_extras_are_shell_quoted(self, run):
        import shlex
        run.side_effect = ['dev.example.app/.MainActivity', '', 'Status: ok']
        self.backend.execute('apps.launch', {'app':'dev.example.app','locale':'hi-IN','args':{'greeting':"हैलो'; echo BAD",'count':3,'enabled':True}})
        commands=[shlex.split(c.args[0][-1]) for c in run.call_args_list]
        self.assertEqual(commands[1], ['cmd','locale','set-app-locales','dev.example.app','--user','current','--locales','hi-IN'])
        self.assertIn("हैलो'; echo BAD", commands[2])
        self.assertIn('--ez', commands[2])
        self.assertIn('--ei', commands[2])

    @patch('app_pilot.android.run')
    def test_bad_launch_args_prevent_locale_mutation(self, run):
        with self.assertRaises(QAError):
            self.backend.execute('apps.launch', {'app':'dev.example.app','locale':'hi-IN','args':['--device','other']})
        run.assert_not_called()

    @patch('app_pilot.android.run')
    def test_malformed_log_filter_is_rejected_before_adb(self, run):
        for value in ('pid=abc','subsystem=x','message','level=INVALID','message='):
            with self.assertRaises(QAError):
                self.backend.execute('logs.get', {'filters':[value]})
        run.assert_not_called()

    @patch('app_pilot.android.run')
    def test_log_filter_and_negation_use_process_snapshot(self, run):
        run.side_effect=['PID NAME\n100 dev.example.app\n200 other.app\n',
            '11-21 12:00:00.001 100 101 I Demo : keep first\n11-21 12:00:00.002 100 101 E Demo : skip noise\n11-21 12:00:00.003 200 201 I Demo : keep other\n11-21 12:00:00.004 100 101 I Demo : keep last\n']
        result=self.backend.execute('logs.get', {'limit':1,'filters':['process=dev.example.app','level=info','message!=noise','tag=Demo']})
        self.assertIn('keep last', result['text'])
        self.assertNotIn('first', result['text'])
        self.assertEqual(result['matched'],1)






if __name__ == '__main__':
    unittest.main()
