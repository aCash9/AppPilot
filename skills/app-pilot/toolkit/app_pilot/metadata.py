"""Read-only installed-app metadata; unavailable fields remain explicit."""
from pathlib import Path
import plistlib
import re
from .core import QAError


def installed_entry(inventory, app):
    apps = inventory.get('apps', inventory.get('packages', []))
    if isinstance(apps, dict):
        return apps.get(app)
    for item in apps:
        if item == app:
            return {}
        if isinstance(item, dict) and item.get('id', item.get('bundleIdentifier')) == app:
            return item
    return None


def app_info(backend, device, app):
    if not isinstance(app, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', app):
        raise QAError('invalid_argument', 'Provide a package/bundle identifier, not an app display name')
    entry = installed_entry(backend.execute('apps.list', {}), app)
    if entry is None:
        raise QAError('app_not_installed', 'Ask the developer to install the new build on the selected emulator', {'app': app})
    result = {'app': app, 'installed': True, 'version': None, 'build': None,
              'installed_at': None, 'updated_at': None}
    if device.startswith('android:'):
        text = backend.shell('dumpsys', 'package', app)
        for name, pattern in {'version': r'\bversionName=([^\r\n]+)', 'build': r'\bversionCode=(\d+)',
                              'installed_at': r'\bfirstInstallTime=([^\r\n]+)', 'updated_at': r'\blastUpdateTime=([^\r\n]+)'}.items():
            match = re.search(pattern, text)
            result[name] = match.group(1).strip() if match else None
        result['timestamp_source'] = 'Android package manager; device-local time, timezone not inferred'
    else:
        metadata = dict(entry)
        if not all(metadata.get(key) for key in ('CFBundleShortVersionString', 'CFBundleVersion', 'CFBundleExecutable')):
            try:
                bundle = Path(backend.sim('get_app_container', app, 'app').strip())
                with (bundle / 'Info.plist').open('rb') as source:
                    metadata.update(plistlib.load(source))
            except (QAError, OSError, ValueError, TypeError):
                result['metadata_note'] = 'Some bundle metadata could not be read'
        result.update(version=metadata.get('CFBundleShortVersionString'), build=metadata.get('CFBundleVersion'), executable=metadata.get('CFBundleExecutable'))
        result['timestamp_source'] = 'Authoritative iOS installation/update timestamps are not exposed here; file mtimes are not substituted'
    return result
