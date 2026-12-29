"""Independent adb backend. Coordinates are physical display pixels."""
import base64
import hashlib
import json
import math
import os
import uuid
import re
import shlex
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from .core import QAError, run, write_artifact, FIELDS


class Backend:
    def __init__(self, device, state_dir):
        self.serial = device.removeprefix('android:')
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def discover():
        result = []
        for line in run(['adb', 'devices', '-l']).splitlines()[1:]:
            parts = line.split()
            if len(parts) < 2:
                continue
            fields = dict(p.split(':', 1) for p in parts[2:] if ':' in p)
            result.append(dict(id='android:' + parts[0], platform='android',
                               name=fields.get('model', parts[0]).replace('_', ' '),
                               usb=bool(fields.get('usb')),
                               state=parts[1], kind='emulator' if parts[0].startswith('emulator-') else 'device'))
        return result

    def adb(self, *args, **kwargs):
        return run(['adb', '-s', self.serial, *map(str, args)], **kwargs)

    def shell(self, *args, **kwargs):
        # adb shell joins arguments; quote on the device shell, never host shell.
        return self.adb('shell', shlex.join(list(map(str, args))), **kwargs)

    def _tree(self):
        path = '/data/local/tmp/app-pilot-window-' + uuid.uuid4().hex + '.xml'
        try:
            self.shell('uiautomator', 'dump', path, timeout=40)
            xml = self.shell('cat', path)
        finally:
            try:
                self.shell('rm', '-f', path)
            except QAError:
                pass
        try:
            root = ET.fromstring(xml)
        except ET.ParseError as exc:
            raise QAError('device_error', 'Invalid UI hierarchy: ' + str(exc))
        identity = hashlib.sha256(xml.encode()).hexdigest()[:20]
        elements = []
        for i, node in enumerate(root.iter('node')):
            attrs = dict(node.attrib)
            attrs['ref'] = identity + ':' + str(i)
            # AOSP UIAutomator's dumper traverses only isVisibleToUser children.
            # The initial root is exempt from that check, so keep it unknown.
            if i > 0:
                attrs['visible'] = True
                attrs['visibility_source'] = 'UIAutomator visible-child traversal; inspect screenshot for visual confirmation'
            elements.append(attrs)
        return dict(snapshot=identity, elements=elements, xml=xml)

    def _screen(self, args):
        from .observation import matches_selector

        tree = self._tree()
        elements = []
        keys = ('ref', 'text', 'resource-id', 'content-desc', 'class', 'bounds', 'focusable',
                'visible', 'enabled', 'clickable', 'scrollable', 'checked', 'selected')
        for node in tree['elements']:
            if args.get('app') and node.get('package') != args['app']:
                continue
            if not matches_selector(node, args):
                continue
            if node.get('visible') is False:
                continue
            bounds = re.fullmatch(r'\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]', node.get('bounds', ''))
            if not bounds:
                continue
            x1, y1, x2, y2 = map(int, bounds.groups())
            if x2 <= x1 or y2 <= y1:
                continue
            if not any(node.get(key) for key in ('text', 'resource-id', 'content-desc')) and not any(
                node.get(key) == 'true' for key in ('clickable', 'scrollable', 'focusable')
            ):
                continue
            elements.append(dict({key: node[key] for key in keys if key in node}, in_viewport=True))
        return {'scope': 'viewport', 'snapshot': tree['snapshot'], 'elements': elements[:256],
                'truncated': len(elements) > 256, 'inspected_count': len(tree['elements']), 'inspection_complete': bool(tree['elements']) and len(elements) <= 256, 'units': 'pixels'}

    def transition(self, app, start, target, expected, timeout_ms):
        request = dict(app=app, start=start, target=target, expected=expected, timeout_ms=timeout_ms)
        try:
            response = self._native('ui.transition', json.dumps(request))
        except QAError as error:
            action = 'not_attempted' if error.code == 'unsupported' else 'unknown'
            return dict(verified=False, action=action, reason=error.code, message=error.message)
        try:
            result = json.loads(response['data'])
        except (TypeError, ValueError):
            result = None
        if (not isinstance(result, dict) or type(result.get('verified')) is not bool or
                result.get('action') not in ('not_attempted', 'tapped', 'unknown') or
                not isinstance(result.get('reason'), str) or
                (result['verified'] and (result['action'] != 'tapped' or result['reason'] != 'expected_visible'))):
            return dict(verified=False, action='unknown', reason='invalid_helper_response')
        return result

    def _point(self, args):
        if 'ref' in args:
            tree = self._tree()
            node = next((n for n in tree['elements'] if n['ref'] == args['ref']), None)
            if node is None:
                raise QAError('stale_ref', 'UI changed or reference is unknown; fetch ui.tree again')
            bounds = list(map(int, re.findall(r'-?\d+', node.get('bounds', ''))))
            if len(bounds) != 4 or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
                raise QAError('invalid_argument', 'Element has no tappable bounds')
            return (bounds[0] + bounds[2]) // 2, (bounds[1] + bounds[3]) // 2
        try:
            return int(args['x']), int(args['y'])
        except (KeyError, ValueError, TypeError):
            raise QAError('invalid_argument', 'Provide ref or integer x and y')

    def execute(self, operation, args):
        if operation not in FIELDS:
            raise QAError('unsupported', 'Operation is outside local feature-QA scope: ' + operation)
        if operation in ('input.text', 'input.fill') and 'ref' in args:
            raise QAError('unsupported', 'Android text acts on the focused field; tap a fresh ref first, then omit ref from text arguments')
        launch_options = self._launch_options(args) if operation == 'apps.launch' else None
        if operation == 'device.info':
            return {'serial': self.serial, 'model': self.shell('getprop', 'ro.product.model').strip(),
                    'android_version': self.shell('getprop', 'ro.build.version.release').strip(),
                    'api_level': self.shell('getprop', 'ro.build.version.sdk').strip()}
        if operation in ('ui.pinch', 'ui.gesture', 'input.keys'):
            return self._native(operation, json.dumps(args))
        if operation == 'keyboard.hide':
            state = self.execute('keyboard.status', {})
            if not state['visible']:
                return state
            self.shell('input', 'keyevent', 'KEYCODE_BACK')
            for _ in range(20):
                state = self.execute('keyboard.status', {})
                if not state['visible']:
                    return state
                time.sleep(.1)
            raise QAError('device_error', 'IME remained visible after Back; custom keyboards may require application-specific handling')
        if operation == 'keyboard.status':
            output = self.shell('dumpsys', 'input_method')
            match = re.search(r'(?:mInputShown|mIsInputViewShown)=(true|false)', output)
            if not match:
                raise QAError('unsupported', 'OS input-method dump has no recognized visibility field')
            return {'visible': match.group(1) == 'true'}
        if operation == 'ui.screen':
            return self._screen(args)
        if operation == 'ui.tree':
            return self._tree()
        if operation in ('ui.tap', 'ui.double_tap', 'ui.long_press'):
            x, y = self._point(args)
            if operation == 'ui.double_tap':
                return self._native(operation, json.dumps({'x': x, 'y': y}))
            if operation == 'ui.long_press':
                out = self.shell('input', 'swipe', x, y, x, y, self._duration(args, 800))
            else:
                out = self.shell('input', 'tap', x, y)
            return {'output': out}
        if operation in ('ui.drag', 'ui.swipe'):
            if operation == 'ui.drag' and ('from_ref' in args or 'to_ref' in args):
                start = self._point({'ref': args['from_ref']}) if 'from_ref' in args else (int(args['x1']), int(args['y1']))
                end = self._point({'ref': args['to_ref']}) if 'to_ref' in args else (int(args['x2']), int(args['y2']))
                args = dict(args, x1=start[0], y1=start[1], x2=end[0], y2=end[1])
            if operation == 'ui.drag':
                return self._native(operation, json.dumps(args))
            if operation == 'ui.swipe' and 'direction' in args:
                size = self.execute('screen.size', {})
                width, height = size['width'], size['height']
                direction = args['direction']
                if direction not in ('up', 'down', 'left', 'right'):
                    raise QAError('invalid_argument', 'direction must be up, down, left, or right')
                span = height if direction in ('up', 'down') else width
                distance = int(args.get('distance', span // 2))
                if not 1 <= distance < span:
                    raise QAError('invalid_argument', 'distance must be smaller than display dimension')
                x, y = width // 2, height // 2
                low, high = span // 2 - distance // 2, span // 2 + (distance + 1) // 2
                coords = {'up': [x, high, x, low], 'down': [x, low, x, high],
                          'left': [high, y, low, y], 'right': [low, y, high, y]}[direction]
            else:
                coords = [int(args[k]) for k in ('x1', 'y1', 'x2', 'y2')]
            return {'output': self.shell('input', 'swipe', *coords, self._duration(args, 350))}
        if operation == 'screen.size':
            out = self.shell('wm', 'size')
            sizes = re.findall(r'(\d+)x(\d+)', out)
            if not sizes:
                raise QAError('device_error', 'Cannot read display size: ' + out)
            w, h = map(int, sizes[-1])
            rotation = self.execute('orientation.get', {}).get('rotation')
            if rotation in (1, 3):
                w, h = h, w
            return {'width': w, 'height': h, 'coordinate_space': 'display pixels'}
        if operation == 'screen.screenshot':
            path = Path(args['path']).expanduser().absolute()
            if path.exists() or path.is_symlink():
                raise QAError('invalid_argument', 'Artifact path already exists')
            if any(key in args for key in ('crop', 'scale', 'max_size')) or args.get('format', 'png') != 'png':
                result = self._native('screen.screenshot', json.dumps(args))
                name = result.get('data', '')
                if not re.fullmatch(r'qa-[a-f0-9]+\.(png|jpeg)', name):
                    raise QAError('device_error', 'Invalid native screenshot path')
                try:
                    data = self.adb('exec-out', 'run-as', 'dev.apppilot.helper', 'cat', 'files/' + name, binary=True)
                finally:
                    self.shell('run-as', 'dev.apppilot.helper', 'rm', '-f', 'files/' + name)
            else:
                data = self.adb('exec-out', 'screencap', '-p', binary=True)
            if not (data.startswith(b'\x89PNG\r\n\x1a\n') if args.get('format', 'png') == 'png' else data.startswith(b'\xff\xd8\xff')):
                raise QAError('device_error', 'Device returned invalid screenshot format')
            write_artifact(path, data)
            return {'path': str(path), 'bytes': len(data)}
        if operation == 'helper.install':
            path = Path(args['path']).expanduser().absolute()
            if not path.is_file():
                raise QAError('invalid_argument', 'Helper APK path is not a file')
            from .devices import sdk_path
            candidates = sorted((sdk_path() / 'build-tools').glob('*/aapt2'), reverse=True)
            if not candidates:
                raise QAError('setup_required', 'Installed Android build-tools/aapt2 is required to verify the helper APK before installation')
            badging = run([str(candidates[0]), 'dump', 'badging', str(path)])
            package = re.search(r"^package: name='([^']+)'", badging, re.MULTILINE)
            if not package or package.group(1) != 'dev.apppilot.helper':
                raise QAError('invalid_argument', 'helper.install accepts only the dev.apppilot.helper APK built from this skill')
            out = self.adb('install', '-r', str(path), timeout=180)
            if 'Success' not in out:
                raise QAError('device_error', 'Helper installation was not confirmed by adb')
            return {'output': out}
        if operation == 'helper.status':
            installed = self.shell('pm', 'path', 'dev.apppilot.helper').startswith('package:')
            return {'installed': installed, 'app': 'dev.apppilot.helper'}
        if operation == 'helper.uninstall':
            out = self.adb('uninstall', 'dev.apppilot.helper')
            if 'Success' not in out:
                raise QAError('device_error', 'Helper removal was not confirmed by adb')
            return {'output': out}
        if operation == 'input.fill':
            result = self._native(operation, args.get('text', ''))
            if args.get('submit'):
                self.shell('input', 'keyevent', 'KEYCODE_ENTER')
            return result
        if operation == 'input.text':
            value = args['text']
            if not isinstance(value, str):
                raise QAError('invalid_argument', 'text must be a string')
            if not value.isascii() or any(c in value for c in '\n\r\t') or '%s' in value:
                result = self._native(operation, value)
                if args.get('submit'):
                    self.shell('input', 'keyevent', 'KEYCODE_ENTER')
                return result
            output = self.shell('input', 'text', value.replace(' ', '%s'))
            if args.get('submit'):
                output += self.shell('input', 'keyevent', 'KEYCODE_ENTER')
            return {'output': output}
        if operation == 'input.button':
            names = {'home': 'KEYCODE_HOME', 'back': 'KEYCODE_BACK', 'enter': 'KEYCODE_ENTER', 'power': 'KEYCODE_POWER', 'volume_up': 'KEYCODE_VOLUME_UP', 'volume_down': 'KEYCODE_VOLUME_DOWN', 'recent': 'KEYCODE_APP_SWITCH', 'tab': 'KEYCODE_TAB', 'delete': 'KEYCODE_DEL'}
            key = str(args['button'])
            if key not in names and not re.fullmatch(r'KEYCODE_[A-Z0-9_]+|\d+', key):
                raise QAError('invalid_argument', 'Unknown Android button')
            return {'output': self.shell('input', 'keyevent', names.get(key, key))}
        if operation == 'open_url':
            return {'output': self.shell('am', 'start', '-W', '-a', 'android.intent.action.VIEW', '-d', args['url'])}
        if operation == 'apps.list':
            out = self.shell('pm', 'list', 'packages')
            return {'apps': [{'id': line[8:]} for line in out.splitlines() if line.startswith('package:')]}
        if operation == 'apps.foreground':
            out = self.shell('dumpsys', 'activity', 'activities')
            match = re.search(r'(?:mResumedActivity|topResumedActivity).*?\s([\w.]+)/(\S+)', out)
            return {'app': match.group(1) if match else None, 'activity': match.group(2) if match else None}
        if operation.startswith('apps.'):
            package = args.get('app', args.get('package', ''))
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+', package):
                raise QAError('invalid_argument', 'Provide a valid Android package in app')
            if operation == 'apps.launch':
                if 'activity' in args:
                    activity = args['activity']
                    component = activity if '/' in activity else package + '/' + activity
                    if not component.startswith(package + '/') or not re.fullmatch(r'[A-Za-z0-9_.$]+/[A-Za-z0-9_.$]+', component):
                        raise QAError('invalid_argument', 'activity must identify a component in the requested app')
                else:
                    resolved = self.shell('cmd', 'package', 'resolve-activity', '--brief', package).strip().splitlines()
                    component = resolved[-1] if resolved else ''
                if '/' not in component:
                    raise QAError('device_error', 'No launchable activity: ' + component)
                locale, extra_arguments = launch_options
                if locale is not None:
                    output = self.shell('cmd', 'locale', 'set-app-locales', package, '--user', 'current', '--locales', locale)
                    if re.search(r'(?im)(exception|error|unknown command|not found)', output):
                        raise QAError('device_error', 'Platform rejected per-app locale configuration')
                out = self.shell('am', 'start', '-W', '-n', component, *extra_arguments)
                if 'Error:' in out or 'Exception' in out:
                    raise QAError('device_error', out)
            elif operation == 'apps.terminate':
                out = self.shell('am', 'force-stop', package)
            else:
                raise QAError('unsupported', operation)
            return {'output': out}
        if operation == 'orientation.get':
            out = self.shell('dumpsys', 'input')
            match = re.search(r'SurfaceOrientation:\s*(\d)', out)
            return {'rotation': int(match.group(1)) if match else None, 'raw': out if not match else None}
        if operation == 'orientation.set':
            rotations = {'portrait': 0, 'landscape': 1, 'landscape-left': 1, 'landscape-right': 3, 'portrait-upside-down': 2, 'portrait_upside_down': 2, 'landscape_right': 3}
            value = args.get('orientation')
            if value == 'auto':
                self.shell('settings', 'put', 'system', 'accelerometer_rotation', 1)
            elif value in rotations:
                self.shell('settings', 'put', 'system', 'accelerometer_rotation', 0)
                self.shell('settings', 'put', 'system', 'user_rotation', rotations[value])
            else:
                raise QAError('invalid_argument', 'orientation: portrait, landscape, portrait_upside_down, landscape_right, auto')
            return {'orientation': value}
        if operation == 'location.clear':
            if not self.serial.startswith('emulator-'):
                raise QAError('unsupported', 'Location control requires a local Android emulator')
            return {'output': self._console('geo', 'fix', 0, 0), 'note': 'Reset policy sends a zero-coordinate fix (0,0); it does not restore real GPS'}
        if operation == 'location.set':
            if not self.serial.startswith('emulator-'):
                raise QAError('unsupported', 'Location control requires a local Android emulator')
            lat, lon = float(args['latitude']), float(args['longitude'])
            if not -90 <= lat <= 90 or not -180 <= lon <= 180:
                raise QAError('invalid_argument', 'Invalid geographic coordinates')
            return {'output': self._console('geo', 'fix', lon, lat)}
        if operation in ('clipboard.get', 'clipboard.set'):
            return self._native(operation, args.get('text', ''))
        if operation == 'logs.get':
            return self._logs(args)
        if operation in ('crashes.list', 'crashes.get') and args.get('app'):
            raise QAError('unsupported', 'Android DropBox reports cannot currently be reliably scoped by app; omit app only for an explicitly system-scoped investigation')
        if operation == 'crashes.list':
            return {'text': self.shell('dumpsys', 'dropbox'), 'source': 'Android DropBox index (permissions vary)'}
        if operation == 'crashes.get':
            tag = args.get('id', args.get('tag', 'data_app_crash'))
            if not re.fullmatch(r'[A-Za-z0-9_]+', tag):
                raise QAError('invalid_argument', 'Invalid crash tag')
            return {'text': self.shell('dumpsys', 'dropbox', '--print', tag), 'tag': tag}
        raise QAError('unsupported', 'Android operation unavailable: ' + operation)

    @staticmethod
    def _launch_options(args):
        if any(key in args for key in ('env', 'environment')):
            raise QAError('unsupported', 'Android activity launch does not support an arbitrary process environment; no environment values are ignored')
        locale = args.get('locale')
        if locale is not None and (not isinstance(locale, str) or (locale and not re.fullmatch(r'[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*(?:,[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*)*', locale))):
            raise QAError('invalid_argument', 'locale must be BCP47 language tags separated by commas, or empty to reset')
        names = [name for name in ('args', 'arguments', 'launch_args', 'extras') if name in args]
        if len(names) > 1:
            raise QAError('invalid_argument', 'Provide one of args, arguments, launch_args or extras')
        values = args.get(names[0], {}) if names else {}
        output = []
        def text(value):
            if not isinstance(value, str) or '\x00' in value:
                raise QAError('invalid_argument', 'Intent extra keys/strings must be text without NUL')
            return value
        if isinstance(values, dict):
            for key, value in values.items():
                text(key)
                if not key:
                    raise QAError('invalid_argument', 'Intent extra keys must be nonempty')
                if value is None:
                    output += ['--esn', key]
                elif isinstance(value, bool):
                    output += ['--ez', key, str(value).lower()]
                elif isinstance(value, int):
                    if not -(2**63) <= value < 2**63:
                        raise QAError('invalid_argument', 'Intent integer exceeds signed 64-bit range')
                    output += ['--ei' if -(2**31) <= value < 2**31 else '--el', key, str(value)]
                elif isinstance(value, float):
                    if not math.isfinite(value):
                        raise QAError('invalid_argument', 'Intent float must be finite')
                    output += ['--ef', key, str(value)]
                elif isinstance(value, str):
                    output += ['--es', key, text(value)]
                else:
                    raise QAError('invalid_argument', 'Intent extras support scalar string, bool, integer, float or null values')
        elif isinstance(values, list):
            # Android intent flags only. Never accept target overrides or shell text.
            count = {'--es': 2, '-e': 2, '--ez': 2, '--ei': 2, '--el': 2, '--ef': 2, '--eu': 2, '--esn': 1,
                     '-a': 1, '-d': 1, '-t': 1, '-c': 1, '-f': 1}
            position = 0
            while position < len(values):
                flag = text(values[position])
                if flag not in count or position + count[flag] >= len(values):
                    raise QAError('invalid_argument', 'Unknown or incomplete Android intent argument')
                items = [text(value) for value in values[position + 1:position + count[flag] + 1]]
                try:
                    if flag in ('--ei', '--el', '-f'):
                        number = int(items[-1], 0) if items[-1].startswith(('0x', '-0x')) else int(items[-1])
                        minimum, maximum = (-(2**31), 2**31 - 1) if flag != '--el' else (-(2**63), 2**63 - 1)
                        if not minimum <= number <= maximum:
                            raise ValueError('range')
                    if flag == '--ef' and not math.isfinite(float(items[-1])):
                        raise ValueError('nonfinite')
                    if flag == '--ez' and items[-1].lower() not in ('true', 'false'):
                        raise ValueError('boolean')
                except ValueError:
                    raise QAError('invalid_argument', 'Invalid typed Android intent extra')
                output += [flag, *items]
                position += count[flag] + 1
        else:
            raise QAError('invalid_argument', 'args must be an intent-extras object or array of supported Android intent flag tokens')
        return locale, output

    def _logs(self, args):
        if 'seconds' in args:
            raise QAError('unsupported', 'Android logs use a bounded record limit, not a time window; omit seconds and use limit')
        if args.get('stream') or 'since' in args:
            raise QAError('unsupported', 'Use bounded collection; streaming/since selection is not implemented here')
        limit = int(args.get('limit', args.get('lines', 500)))
        if not 1 <= limit <= 10000:
            raise QAError('invalid_argument', 'limit must be 1..10000')
        expressions = args.get('filters', args.get('filter', []))
        if isinstance(expressions, str):
            expressions = [expressions]
        if not isinstance(expressions, list):
            raise QAError('invalid_argument', 'filters must be an array of key=value or key!=value expressions')
        expressions = list(expressions)
        for key in ('pid', 'process', 'tag', 'level', 'message'):
            if key in args:
                expressions.append(key + '=' + str(args[key]))
        parsed = []
        levels = {'verbose':'V', 'debug':'D', 'info':'I', 'warn':'W', 'warning':'W', 'error':'E', 'fatal':'F', 'assert':'A'}
        for expression in expressions:
            if not isinstance(expression, str) or '\x00' in expression:
                raise QAError('invalid_argument', 'Log filter must be text without NUL')
            match = re.fullmatch(r'(pid|process|tag|level|message)(!?=)(.+)', expression)
            if not match:
                raise QAError('invalid_argument', 'Unknown or malformed Android log filter; supported keys: pid, process, tag, level, message')
            key, operator, value = match.groups()
            if key == 'pid' and not value.isdigit():
                raise QAError('invalid_argument', 'pid filter must be numeric')
            if key == 'level':
                value = levels.get(value.lower(), value.upper())
                if value not in ('V','D','I','W','E','F','A','S'):
                    raise QAError('invalid_argument', 'Unknown log level')
            parsed.append((key, operator, value))
        processes = {}
        if any(key == 'process' for key, _, _ in parsed):
            for line in self.shell('ps', '-A', '-o', 'PID,NAME').splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) == 2 and parts[0].isdigit():
                    processes[parts[0]] = parts[1]
        text = self.adb('logcat', '-d', '-t', 10000 if parsed else limit, '-v', 'threadtime')
        rows = []
        pattern = re.compile(r'^\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\.\d+\s+(\d+)\s+\d+\s+([VDIWEFAS])\s+(.+?)\s*:\s?(.*)$')
        for line in text.splitlines():
            if parsed:
                match = pattern.match(line)
                if not match:
                    continue
                pid, level, tag, message = match.groups()
                values = {'pid':pid,'process':processes.get(pid, ''),'level':level,'tag':tag.strip(),'message':message}
                accepted = True
                for key, operator, wanted in parsed:
                    matches = wanted in values[key] if key == 'message' else wanted == values[key]
                    if matches != (operator == '='):
                        accepted = False
                        break
                if not accepted:
                    continue
            rows.append(line)
        rows = rows[-limit:]
        return {'text':'\n'.join(rows), 'matched':len(rows), 'scan_limit':10000 if parsed else limit,
                'filter_semantics':'AND; message is substring; other fields exact; != negates; process names use current ps snapshot'}

    def _console(self, *args):
        output = self.adb('emu', *args)
        if re.search(r'(?m)^KO:', output):
            raise QAError('device_error', 'Emulator rejected console operation')
        return output


    def _native(self, operation, text):
        if not isinstance(text, str):
            raise QAError('invalid_argument', 'text must be a string')
        installed = self.shell('pm', 'path', 'dev.apppilot.helper')
        if not installed.startswith('package:'):
            raise QAError('unsupported', 'Optional original Android helper is not installed. Build native/android/build.py then explicitly helper.install with the APK path; no automatic installation occurs')
        payload = base64.b64encode(text.encode('utf-8')).decode('ascii')
        timeout = 30
        if operation.startswith('ui.'):
            parameters = json.loads(text)
            duration = int(parameters.get('duration_ms', 500)) + int(parameters.get('hold_ms', 0))
            if operation == 'ui.transition':
                duration = parameters['timeout_ms'] + 5000
            if operation == 'ui.gesture':
                duration = sum(float(action.get('duration_ms', float(action.get('duration', 0)) * 1000)) for action in parameters.get('actions', []))
            timeout = max(30, duration / 1000 + 15)
        output = self.shell('am', 'instrument', '-w', '-e', 'operation', operation,
                            '-e', 'payload', payload,
                            'dev.apppilot.helper/.QAInstrumentation', timeout=timeout)
        result = {}
        for line in output.splitlines():
            if line.startswith('INSTRUMENTATION_RESULT: '):
                key, separator, value = line[len('INSTRUMENTATION_RESULT: '):].partition('=')
                if separator:
                    result[key] = value
        if result.get('qa_status') != 'ok':
            raise QAError('device_error', 'Android helper operation failed; field focus, accessibility support or helper Activity focus may be unavailable')
        if operation == 'clipboard.get':
            try:
                return {'text': base64.b64decode(result.get('data', ''), validate=True).decode('utf-8'),
                        'note': 'Clipboard helper temporarily took foreground focus'}
            except (ValueError, UnicodeError):
                raise QAError('device_error', 'Invalid clipboard helper response')
        return {'data': result.get('data', ''), 'operation': operation, 'helper': 'dev.apppilot.helper',
                'note': 'Accessibility append/fill' if operation.startswith('input.') else 'Clipboard helper temporarily took foreground focus'}

    @staticmethod
    def _duration(args, default):
        value = int(args.get('duration_ms', default))
        if not 1 <= value <= 60000:
            raise QAError('invalid_argument', 'duration_ms must be 1..60000')
        return value


# Public local-QA capabilities only. Declarations are not live-app verdicts.
CAPABILITIES = {op: {'supported': True, 'note': 'Local Android emulator; SDK/API and app accessibility determine runtime availability'} for op in FIELDS}
CAPABILITIES.update({
    'helper.install': {'supported': True, 'note': 'Verifies helper package identity with installed aapt2 before explicitly installing the selected helper APK'},
    'input.fill': {'supported': True, 'note': 'Focused editable nonpassword field; explicit helper required; optional submit; refs must be tapped separately'},
    'input.text': {'supported': True, 'note': 'Current focus; ASCII via adb, Unicode/multiline via explicit helper; refs must be tapped separately'},
    'ui.pinch': {'supported': True, 'note': 'Helper; provide center x/y, direction in/out and distance in display pixels'},
    'ui.gesture': {'supported': True, 'note': 'Helper multipointer events; full preflight, released pointers and total duration at most60s'},
    'screen.screenshot': {'supported': True, 'note': 'PNG via adb; crop/scale/JPEG via helper; exclusive host evidence writes'},
    'clipboard.get': {'supported': True, 'note': 'Helper temporarily takes foreground focus'},
    'clipboard.set': {'supported': True, 'note': 'Helper temporarily takes foreground focus'},
    'location.clear': {'supported': True, 'note': 'Emulator reset sends (0,0); does not restore real GPS'},
    'logs.get': {'supported': True, 'note': 'Bounded logcat record count; exact process from current ps snapshot; no seconds time-window option'},
    'crashes.list': {'supported': True, 'note': 'System DropBox index, permission-dependent; app filtering unsupported'},
    'crashes.get': {'supported': True, 'note': 'DropBox tag entries; individual incident/time selection and app filtering unsupported'},
})
