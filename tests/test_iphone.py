"""Signed device path fixtures. No device contact or provisioning."""
import base64
import json
from pathlib import Path
import plistlib
import sys
import struct
import zlib
import hashlib
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills/app-pilot/toolkit'))
from app_pilot import iphone
from app_pilot.pixels import Frame
from app_pilot.core import QAError
from app_pilot.metadata import app_info

UDID = '00008000-0000000000000001'


class PhoneTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.phone = iphone.Phone(UDID, 'com.example.beta')
        self.phone.session_dir = self.root
        state = patch.object(iphone, 'state_root', return_value=self.root)
        state.start()
        self.addCleanup(state.stop)
        self.source = self.root/'AppPilot_iphoneos27-arm64.xctestrun'
        self.source.write_bytes(plistlib.dumps({'AppPilotTests':{'EnvironmentVariables':{}}}))
        config = self.root/('ios-helper-'+UDID+'.json')
        config.write_text(json.dumps(dict(target=UDID,xctestrun=str(self.source))))

    def test_wired_physical_only(self):
        def device(transport, tunnel, paired='paired'):
            return dict(hardwareProperties=dict(deviceType='iPhone',udid=UDID),
                        connectionProperties=dict(pairingState=paired,transportType=transport,tunnelState=tunnel))
        with patch.object(iphone,'control',return_value=dict(devices=[
                device('wired','disconnected'), device('wired','unavailable'),device('sameMachine','connected'),
                device('wired','connected','unpaired'),device('network','connected')])):
            self.assertEqual([d['id'] for d in iphone.discover()],['iphone:'+UDID])

    def test_locked_phone_is_distinct_from_failed_discovery(self):
        with patch.object(iphone,'control',return_value={'passcodeRequired':True}) as call:
            with self.assertRaises(QAError) as error:
                self.phone.inventory()
        self.assertEqual(error.exception.code,'device_locked')
        self.assertEqual(call.call_count,1)

    def test_only_selected_build(self):
        with patch.object(iphone,'control',return_value={'apps':[
                dict(bundleIdentifier='com.example',bundleVersion='2'),
                dict(bundleIdentifier=self.phone.app,version='beta',bundleVersion='3',name='Beta')]}):
            self.assertEqual(app_info(self.phone,'iphone:'+UDID,self.phone.app)['build'],'3')
            with self.assertRaises(QAError):
                app_info(self.phone,'iphone:'+UDID,'com.example')

    def test_scoped_action_and_frame_share_one_test(self):
        requests = []
        def run(argv,**kwargs):
            if argv[0]=='xcodebuild':
                self.assertIn('platform=iOS,id='+UDID,argv)
                plan=plistlib.loads(Path(argv[argv.index('-xctestrun')+1]).read_bytes())
                value=plan['AppPilotTests']['EnvironmentVariables']['APP_PILOT_REQUEST']
                requests.append(json.loads(base64.b64decode(value)))
                return 'APP_PILOT_RESULT:'+base64.b64encode(b'{"scale":3,"pixel_width":300,"pixel_height":600}').decode()
            folder=Path(argv[argv.index('--output-path')+1])
            folder.mkdir()
            (folder/'frame.png').write_bytes(b'fixture')
        with patch.object(iphone,'run',side_effect=run):
            self.phone.execute('ui.tap',dict(app=self.phone.app,x=40,y=30))
            self.phone.execute('screen.screenshot',dict(path=str(self.root/'saved.png')))
        self.assertEqual(len(requests),1)
        self.assertEqual(requests[0]['op'],'ui.tap')
        self.assertEqual((self.root/'saved.png').read_bytes(),b'fixture')
        self.assertEqual(list(self.root.glob('*.xctestrun')),[self.source])

    def test_wrong_app_and_unknown_outcome(self):
        with patch.object(iphone,'run',side_effect=QAError('timeout','unknown')) as run:
            with self.assertRaises(QAError):
                self.phone.execute('ui.tap',dict(app='other',x=0,y=0))
            run.assert_not_called()
            with self.assertRaises(QAError):
                self.phone.execute('ui.tap',dict(app=self.phone.app,x=0,y=0))
            run.assert_called_once()

    def test_hdr_rgba16_region_uses_eight_byte_pixel_stride(self):
        def chunk(tag, data):
            return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
        path = self.root/'hdr.png'
        path.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',2,1,16,6,0,0,0))+
                         chunk(b'IDAT',zlib.compress(bytes([1]+[2]*8+[3]*8)))+chunk(b'IEND',b''))
        self.assertEqual(Frame(path).region([1,0,1,1]),hashlib.sha256(bytes([5]*8)).hexdigest())

    def test_lost_usb_ack_only_polls_original_response(self):
        from app_pilot.phone_session import WiredRunner
        from unittest.mock import Mock
        runner = WiredRunner.__new__(WiredRunner)
        runner.failed = False
        runner.process = Mock()
        runner.process.poll.return_value = None
        runner.send = Mock(side_effect=QAError('command_failed','lost acknowledgement'))
        runner.receive = Mock(return_value={'sequence':1})
        self.assertEqual(runner.request('ui.tap',{}),{'sequence':1})
        runner.send.assert_called_once()
        runner.receive.assert_called_once()
        runner.receive.side_effect = QAError('timeout','unknown')
        with self.assertRaises(QAError):
            runner.request('ui.swipe',{})
        with self.assertRaises(QAError):
            runner.request('ui.swipe',{})
        self.assertEqual(runner.send.call_count,2)

    def test_previous_usb_result_cannot_complete_next_request(self):
        from app_pilot.phone_session import WiredRunner
        from unittest.mock import Mock
        runner = WiredRunner.__new__(WiredRunner)
        runner.process = Mock()
        runner.process.poll.return_value = None
        runner.sequence = 2
        runner.domain = []
        runner.remote = 'fixture/'
        runner.local = self.root
        numbers = iter([1,2])
        def copy(argv, **kwargs):
            Path(argv[-1]).write_text(json.dumps({'sequence':next(numbers)}))
        with patch('app_pilot.phone_session.run', side_effect=copy) as calls:
            self.assertEqual(runner.receive(2)['sequence'],2)
            self.assertEqual(calls.call_count,2)

    def test_known_sandbox_stops_before_xcode(self):
        import io
        import runpy
        script = Path(__file__).resolve().parents[1]/'skills/app-pilot/scripts/pilot.py'
        pilot = runpy.run_path(str(script))
        for platform in ('ios','iphone'):
            stdout = io.StringIO()
            stdin = io.StringIO(json.dumps(['devices', platform])+'\n')
            with patch('sys.stdin',stdin), patch('sys.stdout',stdout), patch('subprocess.Popen') as proc:
                self.assertEqual(pilot['main'](sandboxed=True),1)
                proc.assert_not_called()
            response = json.loads(stdout.getvalue())
            self.assertEqual(response['code'],'ios_host_required')
            self.assertIn('require_escalated',response['next'])

    def test_sandbox_error_requests_host_retry_and_clears_previous_inventory(self):
        import io
        import runpy
        script = Path(__file__).resolve().parents[1]/'skills/app-pilot/scripts/pilot.py'
        pilot = runpy.run_path(str(script))
        commands = [['devices','iphone'], ['devices','iphone'],
                    ['start','iphone:'+UDID,'org.qa','test'], ['finish']]
        stdin = io.StringIO(''.join(json.dumps(c)+'\n' for c in commands))
        stdin.isatty = lambda: True
        stdout = io.StringIO()
        with patch.object(iphone,'discover',side_effect=[
                [{'id':'iphone:'+UDID}], QAError('command_failed','xcrun exited unsuccessfully')]), \
                patch.object(iphone,'Phone') as phone, patch('sys.stdin',stdin), patch('sys.stdout',stdout):
            self.assertEqual(pilot['main'](),1)
            phone.assert_not_called()
        first, error, stale = map(json.loads,stdout.getvalue().splitlines())
        self.assertTrue(first['ok'])
        self.assertEqual(error['code'],'iphone_discovery_failed')
        self.assertIn('host access',error['next'])
        self.assertIn('["devices","iphone"]',error['next'])
        self.assertIn('unknown',error['error'])
        self.assertFalse(stale['ok'])
