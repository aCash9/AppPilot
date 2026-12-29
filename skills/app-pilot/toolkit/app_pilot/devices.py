"""Local targets and helper configuration shared by the visual and archived runners."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

from .core import QAError
from .paths import runtime_root, state_root, workspace_root

SKILL = Path(__file__).resolve().parents[2]


def sdk_path():
    value = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT')
    if value:
        return Path(value).expanduser()
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Android/sdk'
    if os.name == 'nt':
        return Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Android/Sdk'
    return Path.home() / 'Android/Sdk'


def doctor():
    sdk = sdk_path()
    adb = shutil.which('adb')
    sdk_adb = sdk / 'platform-tools' / ('adb.exe' if os.name == 'nt' else 'adb')
    if not adb and sdk_adb.is_file():
        adb = str(sdk_adb)
    return {'python': sys.version.split()[0], 'android_sdk': str(sdk),
            'tools': {'adb': adb, 'xcrun': shutil.which('xcrun'),
                      'java': shutil.which('java'), 'javac': shutil.which('javac')},
            'workspace_directory': str(workspace_root()), 'runtime_directory': str(runtime_root()), 'state_directory': str(state_root()),
            'devices': 'not contacted', 'third_party_python_packages': [],
            'note': 'Tool presence does not verify device access or native helper readiness'}


def phone_serial(serial):
    # Exclude TCP endpoints and wireless debugging service names.
    return (re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,255}', serial)
            and not serial.startswith('emulator-') and '_adb-tls-' not in serial)


def usb_phones(inventory):
    # ADB -s addresses a serial. Reject ambiguous serials across transports.
    counts = Counter(d['id'] for d in inventory)
    return [d for d in inventory if d.get('kind') == 'device' and d.get('state') == 'device'
            and d.get('usb') is True and counts[d['id']] == 1
            and phone_serial(d['id'].removeprefix('android:'))]


def get_backend(device, run_dir=None, *, android_phone=False):
    if not isinstance(device, str) or ':' not in device:
        raise QAError('invalid_device', 'Use an explicit device ID returned by devices')
    kind, identifier = device.split(':', 1)
    if kind == 'android':
        valid = phone_serial(identifier) if android_phone else re.fullmatch(r'emulator-[0-9]+', identifier)
        if not valid:
            raise QAError('invalid_device', 'Select an Android ID from the requested inventory')
    if kind not in ('android', 'ios-sim') or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}', identifier):
        raise QAError('invalid_device', 'Unknown platform prefix or invalid device identifier')
    root = state_root()
    if kind == 'ios-sim':
        try:
            uuid.UUID(identifier)
        except ValueError:
            raise QAError('invalid_device', 'Use the exact iOS simulator UUID from devices; aliases and names are refused')
    state = root / hashlib.sha256(device.encode()).hexdigest()[:20]
    if kind == 'android':
        from .android import Backend
        if android_phone and not any(d['id'] == device for d in usb_phones(Backend.discover())):
            raise QAError('invalid_device', 'USB connection no longer confirmed. Rediscover the Android phone.')
        backend = Backend(identifier, state)
        backend.session_dir = run_dir
        return backend
    from .ios import Backend
    backend = Backend(identifier, state)
    backend.session_dir = run_dir
    configuration = root / 'ios-helper-simulator.json'
    if configuration.is_file():
        try:
            value = json.loads(configuration.read_text())
            backend.xctestrun = value['xctestrun']
        except (OSError, ValueError, KeyError):
            raise QAError('setup_required', 'Saved iOS helper build configuration is invalid; rebuild the helper')
    return backend


def discover(platform):
    devices, errors = [], []
    if platform in ('all', 'android', 'android-phone'):
        from .android import Backend
        try:
            devices.extend(Backend.discover())
        except QAError as error:
            errors.append({'platform': 'android', **error.as_dict()})
    if platform in ('all', 'ios'):
        from . import ios
        try:
            devices.extend(ios.discover(include_physical=False))
        except QAError as error:
            errors.append({'platform': 'ios', **error.as_dict()})
    if platform == 'android-phone':
        return {'devices': usb_phones(devices), 'errors': errors}
    devices = [d for d in devices if (d.get('kind') == 'emulator' and d.get('state') == 'device') or (d.get('kind') == 'simulator' and d.get('state') == 'Booted')]
    return {'devices': devices, 'errors': errors}


def build_ios_helper(options):
    if sys.platform != 'darwin' or not shutil.which('xcodebuild'):
        raise QAError('tool_missing', 'Building the original iOS helper requires full Xcode on macOS')
    import importlib.util
    from .core import atomic_json, run
    phone = getattr(options, 'iphone', None)
    team = getattr(options, 'team', None)
    if phone and (not re.fullmatch(r'[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}', phone) or
                  not re.fullmatch('[A-Z0-9]{10}', team or '')):
        raise QAError('invalid_argument', 'Supply the iPhone UDID and personal development team ID')
    root = options.output_dir.expanduser().absolute() if options.output_dir else runtime_root() / 'build/ios' / uuid.uuid4().hex
    if root.exists() and any(root.iterdir()):
        raise QAError('artifact_exists', 'Choose a new iOS helper output directory; existing builds are preserved')
    generator = SKILL / 'native/ios/project.py'
    spec = importlib.util.spec_from_file_location('qa_ios_project', generator)
    project = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(project)
    project.generate(root / 'project')
    if phone:
        project_file = root / 'project/AppPilot.xcodeproj/project.pbxproj'
        project_file.write_text(project_file.read_text().replace('org.apppilot.', 'org.apppilot.'+team.lower()+'.'))
    command = ['xcodebuild', 'build-for-testing', '-project', str(root / 'project/AppPilot.xcodeproj'),
               '-scheme', 'AppPilot', '-destination', 'platform=iOS,id='+phone if phone else 'generic/platform=iOS Simulator',
               '-derivedDataPath', str(root / 'products')]
    if phone:
        command += ['DEVELOPMENT_TEAM='+team, '-allowProvisioningUpdates']
    else:
        command.append('CODE_SIGNING_ALLOWED=NO')
    run(command, timeout=600)
    products = root / 'products/Build/Products'
    configurations = sorted(products.glob('*.xctestrun'))
    if len(configurations) != 1:
        raise QAError('build_failed', 'Build did not produce one unambiguous XCTest configuration')
    state = state_root()
    value = {'xctestrun': str(configurations[0]), 'target': phone or 'simulator', 'installed': False}
    if phone:
        value['phone_session'] = 1
    atomic_json(state / ('ios-helper-'+value['target']+'.json'), value)
    return value
