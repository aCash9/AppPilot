"""Explicit, signed Xcode physical iPhone transport for visual runs only."""
import base64
import json
from pathlib import Path
import plistlib
import re
import tempfile

from .core import QAError, run, write_artifact
from .paths import state_root


def control(*args):
    return json.loads(run(['xcrun', 'devicectl', *args, '-q', '-j', '-']))['result']


def discover():
    found = []
    for entry in control('list', 'devices', '--timeout', '12')['devices']:
        hardware = entry.get('hardwareProperties', {})
        connection = entry.get('connectionProperties', {})
        props = entry.get('deviceProperties', {})
        if (hardware.get('deviceType') == 'iPhone' and connection.get('pairingState') == 'paired'
                and connection.get('transportType') == 'wired' and connection.get('tunnelState') != 'unavailable' and hardware.get('udid')):
            found.append(dict(id='iphone:'+hardware['udid'], platform='iphone', name=props.get('name'),
                              developer_mode=props.get('developerModeStatus'), kind='physical'))
    return found


class Phone:
    def __init__(self, device, app):
        if not re.fullmatch(r'[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}', device):
            raise QAError('invalid_device', 'Select an exact connected iPhone UDID')
        self.device, self.app = device, app
        self.pending = None
        self.runner = None
        self.quiet = None

    def inventory(self):
        # Only probe the explicitly selected wired phone. Older Xcode versions
        # may not expose lockState, so leave the foreground check authoritative.
        try:
            state = control('device', 'info', 'lockState', '--device', self.device, '--timeout', '5')
        except (QAError, ValueError, KeyError):
            state = {}
        if state.get('passcodeRequired') is True:
            raise QAError('device_locked', 'Unlock the selected iPhone and bring the requested app to the foreground')
        result = control('device', 'info', 'apps', '--device', self.device, '--include-default-apps',
                         '--bundle-id', self.app)
        return {'apps': {a['bundleIdentifier']: dict(CFBundleVersion=a.get('bundleVersion'),
                        CFBundleShortVersionString=a.get('version'), CFBundleExecutable=a.get('name'))
                         for a in result['apps'] if a['bundleIdentifier'] == self.app}}

    def command(self, op, args):
        config = state_root()/('ios-helper-'+self.device+'.json')
        if not config.is_file():
            raise QAError('setup_required', 'Build and select the signed iPhone helper first')
        selection = json.loads(config.read_text())
        source = Path(selection['xctestrun'])
        if selection['target'] != self.device or 'iphoneos' not in source.name:
            raise QAError('setup_required', 'Wrong device or simulator helper selected')
        plan = plistlib.loads(source.read_bytes())
        request = json.dumps(dict(op=op, args=args)).encode()
        target = plan['AppPilotTests']
        target['EnvironmentVariables']['APP_PILOT_REQUEST'] = base64.b64encode(request).decode()
        target['SystemAttachmentLifetime'] = 'deleteOnSuccess'
        if selection.get('phone_session') == 1:
            from .phone_session import WiredRunner
            if self.runner is None:
                if op != 'phone.observe':
                    raise QAError('session_required', 'Inspect the app before sending physical input')
                self.runner = WiredRunner(self.device, self.session_dir, source, plan)
                info = self.runner.receive(75)
            else:
                info = self.runner.request(op, args)
            if 'error' in info:
                raise QAError(info.get('code','device_error'), info['error'])
            self.pending = base64.b64decode(info.pop('png'), validate=True)
            self.quiet = info.get('quiet')
            return info
        with tempfile.TemporaryDirectory(dir=self.session_dir) as folder:
            result = Path(folder)/'phone.xcresult'
            attachments = Path(folder)/'frames'
            with tempfile.NamedTemporaryFile(suffix='.xctestrun', dir=source.parent) as file:
                plistlib.dump(plan, file)
                file.flush()
                try:
                    output = run(['xcodebuild', 'test-without-building', '-xctestrun', file.name,
                              '-destination', 'platform=iOS,id='+self.device, '-destination-timeout', '20',
                              '-parallel-testing-enabled', 'NO', '-only-testing:AppPilotTests/AppPilotTests/testCommand',
                              '-resultBundlePath', result], timeout=120)
                except QAError as error:
                    stderr = (error.details or {}).get('stderr','')
                    if 'profile has not been explicitly trusted' in stderr and 'xctrunner' in stderr:
                        raise QAError('runner_not_trusted', 'iOS blocked the helper. Check the personal developer '
                                      'profile trust on the iPhone, signing and entitlements.') from error
                    raise
            matches = re.findall(r'APP_PILOT_RESULT:([A-Za-z0-9+/=]+)', output)
            if len(matches) != 1:
                raise QAError('unknown_outcome', 'Missing or ambiguous XCTest response. Inspect before input')
            info = json.loads(base64.b64decode(matches[0]))
            if 'error' in info:
                raise QAError(info.get('code','device_error'), info['error'])
            run(['xcrun','xcresulttool','export','attachments','--path',result,'--output-path',attachments,
                 '--filter','AppPilotFrame*'])
            files = list(attachments.glob('*.png'))
            if len(files) != 1:
                raise QAError('capture_failed', 'Expected one XCTest frame. Inspect before input')
            self.pending = files[0].read_bytes()
            return info

    def execute(self, op, args):
        if op == 'apps.list':
            return self.inventory()
        if op == 'screen.size':
            return self.command('phone.observe', {'app':self.app})
        if op == 'screen.screenshot':
            if self.pending is None:
                self.command('phone.observe', {'app':self.app})
            frame, self.pending = self.pending, None
            return {'path':write_artifact(args['path'], frame)}
        if op in ('ui.tap','ui.long_press','ui.swipe','input.text') and args.get('app') == self.app:
            self.pending = None
            return self.command(op, args)
        raise QAError('unsupported', 'Operation outside physical visual session')

    def close_session(self):
        self.pending = None
        if self.runner:
            self.runner.close()
            self.runner = None
