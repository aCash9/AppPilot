#!/usr/bin/env python3
"""Build only the original, disposable UIKit simulator fixture. Never install it."""
import argparse
from pathlib import Path
import platform
import plistlib
import subprocess
import tempfile


def build(output, arch):
    output = Path(output).expanduser().resolve()
    if output.exists():
        raise SystemExit('Refusing to overwrite existing output: ' + str(output))
    if arch not in ('arm64', 'x86_64'):
        raise SystemExit('Simulator arch must be arm64 or x86_64')
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphonesimulator', '--show-sdk-path'], text=True).strip()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.suffix != '.app':
        raise SystemExit('Output must end in .app')
    info = dict(CFBundleIdentifier='dev.apppilot.fixture', CFBundleName='AppPilotFixture', CFBundleExecutable='AppPilotFixture', CFBundlePackageType='APPL', CFBundleVersion='1', CFBundleShortVersionString='1.0', MinimumOSVersion='17.0', LSRequiresIPhoneOS=True, UIDeviceFamily=[1, 2], UILaunchScreen={}, UIRequiresFullScreen=True, UISupportedInterfaceOrientations=['UIInterfaceOrientationPortrait', 'UIInterfaceOrientationPortraitUpsideDown', 'UIInterfaceOrientationLandscapeLeft', 'UIInterfaceOrientationLandscapeRight'])
    info['UIApplicationSceneManifest'] = {'UIApplicationSupportsMultipleScenes': False, 'UISceneConfigurations': {'UIWindowSceneSessionRoleApplication': [{'UISceneConfigurationName': 'Default Configuration'}]}}
    with tempfile.TemporaryDirectory(prefix='.qa-fixture-', dir=output.parent) as temporary:
        staging = Path(temporary) / output.name
        staging.mkdir()
        (staging / 'Info.plist').write_bytes(plistlib.dumps(info))
        source = Path(__file__).with_name('fixture.swift')
        subprocess.run(['xcrun', '--sdk', 'iphonesimulator', 'swiftc', '-parse-as-library', '-module-cache-path', str(Path(temporary) / 'ModuleCache'), '-sdk', sdk, '-target', arch + '-apple-ios17.0-simulator', str(source), '-o', str(staging / 'AppPilotFixture')], check=True, timeout=120)
        subprocess.run(['codesign', '--force', '--sign', '-', str(staging)], check=True, timeout=30)
        if output.exists():
            raise SystemExit('Output appeared during build; refusing to replace it')
        staging.rename(output)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, help='New .app path')
    parser.add_argument('--arch', choices=['arm64', 'x86_64'], default='arm64' if platform.machine() == 'arm64' else 'x86_64')
    args = parser.parse_args()
    print(build(args.output, args.arch))
