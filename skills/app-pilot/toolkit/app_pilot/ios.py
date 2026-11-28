"""Original iOS adapter using Apple's installed tools and bundled XCTest source."""
import base64
import binascii
import hashlib
import json
import math
import os
from pathlib import Path
import plistlib
import re
import tempfile
import time
import sys
from .core import QAError, run, atomic_json, write_artifact, validate_request, FIELDS

UI_OPS = ('ui.tree', 'ui.screen', 'ui.tap', 'ui.double_tap', 'ui.long_press', 'ui.drag', 'ui.swipe', 'ui.pinch', 'screen.size', 'input.fill', 'input.text', 'input.button', 'apps.foreground')
COMMON = ('apps.list', 'apps.launch', 'apps.terminate', 'screen.screenshot', 'open_url', 'orientation.get', 'orientation.set', 'location.set', 'location.clear', 'clipboard.get', 'clipboard.set')
CAPABILITIES_SIM = {op: {'supported': True, 'notes': 'Apple simctl; XCTest build required for UI/orientation/clipboard.set.'} for op in COMMON + UI_OPS + ('logs.get',)}
CAPABILITIES_SIM.update({op: {'supported': True, 'notes': 'Host diagnostic reports scoped to selected simulator UUID; absence is inconclusive'} for op in ('crashes.list', 'crashes.get')})


def discover(include_physical=False):
    if include_physical:
        raise QAError('unsupported', 'Only local iOS simulators are supported')
    found = []
    try:
        data = json.loads(run(['xcrun', 'simctl', 'list', 'devices', 'available', '--json']))
        for group in data.get('devices', {}).values():
            for item in group:
                found.append(dict(id='ios-sim:' + item['udid'], platform='ios', name=item['name'], state=item['state'], kind='simulator'))
    except QAError as error:
        details = {'errors': [str(error)]}
        stderr = (error.details or {}).get('stderr', '')
        if stderr:
            details['stderr'] = stderr[-2000:]
        if any(term in stderr.lower() for term in ('coresimulator', 'simdiskimaged', 'operation not permitted')):
            details['next_step'] = ('If sandboxed, request host simulator access and rerun devices --platform ios. '
                                    'If host discovery also fails, inspect the host CoreSimulator service.')
        raise QAError('discovery_failed', 'Apple simulator discovery failed', details) from error
    return found


class Backend:
    def __init__(self, device, state_dir):
        self.device = device
        self.state_dir = Path(state_dir)

    def sim(self, command, *args):
        return run(['xcrun', 'simctl', command, self.device, *map(str, args)])

    def session_ready(self):
        run_dir = getattr(self, 'session_dir', None)
        source = os.environ.get('APP_PILOT_XCTESTRUN') or getattr(self, 'xctestrun', None)
        if run_dir is None or not source:
            return False
        from .ios_session import IOSSession
        return IOSSession(run_dir, self.device).ready(Path(source).expanduser().resolve())

    def close_session(self):
        run_dir = getattr(self, 'session_dir', None)
        if run_dir is None:
            return {'closed': False}
        from .ios_session import IOSSession
        return IOSSession(run_dir, self.device).close()

    def wait_screen(self, selector, app, mode, timeout, interval):
        from .observation import observe, condition_met
        args = {key: value for key, value in dict(selector, app=app).items() if value is not None}
        validate_request('ui.screen', args)
        tree = self.native('ui.wait', dict(args, mode=mode, interval=interval, timeout=timeout))
        observation = observe(tree, selector)
        attempts = tree.get('attempts')
        if type(attempts) is not int or attempts < 1 or not condition_met(tree, observation, mode):
            raise QAError('driver_error', 'Native wait returned without evidence for the requested condition', observation)
        return dict(observation, attempts=attempts, condition=mode)

    def native(self, op, args, _refreshed=False, then_screen=False):
        if then_screen:
            if op not in ('ui.tap', 'ui.drag', 'ui.swipe', 'input.fill', 'input.text') or not args.get('app'):
                raise QAError('invalid_argument', '--then-screen requires an explicit app and a tap, drag, swipe, fill or text action')
            validate_request(op, args)
        source = os.environ.get('APP_PILOT_XCTESTRUN') or getattr(self, 'xctestrun', None)
        if not source:
            raise QAError('setup_required', 'Build native/ios original XCTest helper; set APP_PILOT_XCTESTRUN to the resulting .xctestrun file. See native/ios/README.md.')
        source = Path(source).expanduser().resolve()
        try:
            with source.open('rb') as handle:
                config = plistlib.load(handle)
        except (OSError, plistlib.InvalidFileException) as error:
            raise QAError('setup_required', 'Cannot read configured XCTest run file: ' + str(error)) from error
        request_args = dict(args)
        request_args.pop('resolved_unique_ref', None)
        if _refreshed:
            request_args['resolved_unique_ref'] = True
        cached = {}
        cache_path = self.state_dir / 'ios-refs' / (hashlib.sha256(self.device.encode()).hexdigest()[:20] + '.json')
        if any(key in args for key in ('ref', 'from_ref', 'to_ref')):
            try:
                cached = json.loads(cache_path.read_text())
            except (OSError, ValueError):
                cached = {}
            if cached.get('app') == args.get('app'):
                for key in ('ref', 'from_ref', 'to_ref'):
                    node = cached.get('refs', {}).get(args.get(key))
                    if node:
                        request_args[key + '_identifier'] = node.get('identifier', '')
                        if isinstance(node.get('type'), int):
                            request_args[key + '_type'] = node['type']
                        request_args[key + '_label'] = node.get('label', '')
        request = {'op': op, 'args': request_args}
        if op == 'journey':
            steps = args.get('steps')
            if not isinstance(steps, list) or not 1 <= len(steps) <= 100:
                raise QAError('invalid_argument', 'Native journey requires 1..100 steps.')
            delays = []
            allowed = set(UI_OPS) | {'orientation.get', 'orientation.set', 'clipboard.set', 'apps.terminate', 'screen.screenshot'}
            for step in steps:
                if not isinstance(step, dict) or step.get('op') not in allowed:
                    raise QAError('invalid_argument', 'Journey supports only original native operations, without nesting.')
                validate_request(step['op'], step.get('args', {}))
                delay = step.get('delay_ms', 0)
                if isinstance(delay, bool) or not isinstance(delay, int) or not 0 <= delay <= 10000:
                    raise QAError('invalid_argument', 'Native journey delays must be integer 0..10000ms.')
                delays.append(delay)
            if sum(delays) > 60000:
                raise QAError('invalid_argument', 'Native journey total delay exceeds 60000ms.')
            request = {'op': op, 'args': {}, 'steps': steps}
        if then_screen:
            request = {'op': 'journey', 'args': {}, 'steps': [
                request, {'op': 'ui.screen', 'args': {'app': args['app']}}]}
        def launch(mailbox=None):
            if mailbox is None:
                env_key = 'APP_PILOT_REQUEST'
                payload = base64.b64encode(json.dumps(request, ensure_ascii=False).encode()).decode()
            else:
                env_key = 'APP_PILOT_SESSION_DIR'
                payload = mailbox

            def patch(node):
                count = 0
                if isinstance(node, dict):
                    if 'TestBundlePath' in node:
                        env = node.setdefault('EnvironmentVariables', {})
                        env.pop('APP_PILOT_REQUEST', None)
                        env.pop('APP_PILOT_SESSION_DIR', None)
                        env[env_key] = payload
                        count += 1
                    count += sum(patch(child) for child in node.values())
                elif isinstance(node, list):
                    count += sum(patch(child) for child in node)
                return count

            if not patch(config):
                raise QAError('setup_required', 'Configured xctestrun contains no test target.')
            # Keep __TESTROOT__ relative references anchored at the original products.
            with tempfile.NamedTemporaryFile(suffix='.xctestrun', dir=source.parent, delete=False) as handle:
                target = Path(handle.name)
                try:
                    plistlib.dump(config, handle)
                except BaseException:
                    target.unlink(missing_ok=True)
                    raise
            argv = ['xcodebuild', 'test-without-building', '-xctestrun', str(target), '-destination',
                    'platform=iOS Simulator,id=' + self.device, '-destination-timeout', '30',
                    '-only-testing:AppPilotTests/AppPilotTests/testCommand', '-parallel-testing-enabled', 'NO']
            if mailbox is not None:
                argv += ['-test-timeouts-enabled', 'NO']
            return argv, target

        command_error = None
        started = time.monotonic()
        inspection = op in ('ui.screen', 'ui.tree', 'ui.wait')
        runner_timeout = args['timeout'] if op == 'ui.wait' else 180
        budgets = {'startup': 60, 'runner': 20, 'app_activation': 20, 'lookup': 20, 'snapshot': 30, 'traversal': 20, 'complete': 30} if inspection or then_screen or op in ('ui.transition', 'ui.landmark') else None
        if op == 'ui.transition':
            budgets['action'] = 20
            budgets['transition_destination'] = args['timeout_ms'] / 1000
        if then_screen:
            budgets['app_activation'] = 180  # Older helpers keep this phase active during the action.
        print('app-pilot: XCTest is running (bounded by the command deadline). Wait/poll the host process for final JSON; no immediate stdout is not an empty tree.', file=sys.stderr, flush=True)
        run_dir = getattr(self, 'session_dir', None)
        result = None
        if run_dir is not None:
            from .ios_session import IOSSession
            try:
                result = IOSSession(run_dir, self.device).execute(source, launch, request, runner_timeout, budgets)
                output = ''
            except QAError as error:
                if error.code not in ('command_failed', 'timeout'):
                    raise
                command_error, output = error, ''
        else:
            argv, target = launch()
            try:
                output = run(argv, timeout=runner_timeout, **({'phase_timeouts': budgets} if budgets else {}))
            except QAError as error:
                command_error = error
                output = (error.details or {}).get('stdout', '')
            finally:
                target.unlink(missing_ok=True)
        if (op == 'ui.transition' and command_error is not None and command_error.code == 'timeout'
                and (command_error.details or {}).get('phase') == 'transition_destination'):
            return {'verified': False, 'action': 'tapped', 'reason': 'destination_timeout'}
        matches = re.findall(r'APP_PILOT_RESULT:([A-Za-z0-9+/=]+)', output)
        if result is None and not matches:
            details = {'operation': op, 'device': self.device, 'action_outcome': 'unknown; do not replay mutations',
                       'next_step': 'Check the reported phase; use screen.size to isolate runner startup and a screenshot if accessibility is blocked',
                       'native_progress': ((command_error.details or {}).get('native_progress', []) if command_error else [])
                       or re.findall(r'APP_PILOT_(?:PROGRESS|PHASE):[^\r\n]+', output)[-5:],
                       'output_tail': output[-4000:]}
            if command_error is not None:
                details['cause'] = command_error.as_dict()
            if inspection and command_error is not None and command_error.code == 'timeout':
                details.update(phase=(command_error.details or {}).get('phase', 'unknown'),
                               action_outcome='Read-only inspection; app may have been activated; no feature action replayed')
                if op == 'ui.wait':
                    progress = (command_error.details or {}).get('wait_progress')
                    if progress:
                        details.update(previous_observation=progress, attempts=progress['attempts'], condition=args['mode'])
                        if (command_error.details or {}).get('deadline') == 'overall':
                            raise QAError('wait_timeout', 'Wait deadline reached before the condition was verified', details)
                raise QAError('inspection_timeout', 'XCTest inspection exceeded its phase or overall deadline; no UI condition was verified', details)
            raise QAError('xctest_no_result', 'XCTest exited without a helper result; the action may have run.', details)
        if result is None:
            try:
                result = json.loads(base64.b64decode(matches[-1], validate=True))
            except (ValueError, binascii.Error) as error:
                raise QAError('driver_error', 'Native helper returned a malformed result.') from error
        if not isinstance(result, dict):
            raise QAError('driver_error', 'Native helper result must be an object.')
        if op == 'ui.wait' and 'Unknown native operation' in str(result.get('error', '')):
            raise QAError('setup_required', 'Rebuild the iOS helper for single-runner waits and check APP_PILOT_XCTESTRUN')
        if 'error' in result:
            # The helper rejects stale refs before acting. Recover only exact,
            # unique semantic identity; never replay a crash or a partial journey.
            rejected_before_action = (not then_screen or
                                      (result.get('failed_index') == 0 and result.get('results') == []))
            if (rejected_before_action and not _refreshed and command_error is None
                    and 'stale or ambiguous ref' in str(result['error']).lower()
                    and op in ('ui.tap', 'ui.double_tap', 'ui.long_press', 'input.fill', 'input.text')
                    and cached.get('app') == args.get('app')):
                old = cached.get('refs', {}).get(args.get('ref'), {})
                if old.get('identifier'):
                    tree = self.native('ui.screen', {'app': args['app'], 'identifier': old['identifier']})
                    matches = [node for node in tree['elements'] if node.get('identifier') == old['identifier']
                               and node.get('type') == old.get('type')]
                    if len(matches) == 1:
                        refreshed = dict(args, ref=matches[0]['ref'])
                        recovered = self.native(op, refreshed, _refreshed=True, then_screen=then_screen)
                        recovered['ref_recovery'] = 'One stale-ref refresh using unique identifier and type'
                        return recovered
            details = {key: result[key] for key in ('results', 'failed_index', 'state', 'app', 'action') if key in result} or None
            raise QAError(result.get('code', 'driver_error'), result['error'], details)
        if command_error is not None:
            raise command_error
        if then_screen:
            steps = result.get('results')
            if (result.get('completed') != 2 or not isinstance(steps, list) or len(steps) != 2
                    or any(not isinstance(step, dict) for step in steps)
                    or [step.get('op') for step in steps] != [op, 'ui.screen']
                    or any(not isinstance(step.get('result'), dict) for step in steps)):
                raise QAError('driver_error', 'Incomplete action and screen result; inspect state before resuming')
            action, result = (step['result'] for step in steps)
        if then_screen or inspection:
            from .observation import inspection_complete
            if not isinstance(result.get('elements'), list):
                raise QAError('driver_error', 'Native UI result has no elements array; this is not an empty accessibility tree')
            result['tree_status'] = 'available' if result['elements'] or inspection_complete(result) else 'unavailable'
            result['diagnostics'] = {'source': 'XCTest', 'app': args.get('app'), 'element_count': len(result['elements']),
                                     'runner_elapsed_ms': round((time.monotonic() - started) * 1000),
                                     'next_step': 'Use a bounded wait/retry and inspect a screenshot if no elements are returned'}
            atomic_json(cache_path, {'app': args.get('app'), 'refs': {node['ref']: node for node in result.get('elements', []) if isinstance(node, dict) and 'ref' in node}})
        return {'action': action, 'screen': result} if then_screen else result


    def scoped_crashes(self):
        root = Path.home() / 'Library/Logs/DiagnosticReports'
        files = [p for base in (root, root / 'Retired') for p in base.glob('*') if not p.is_symlink() and p.is_file() and p.suffix in ('.ips', '.crash')]
        reports = []
        for path in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:500]:
            if path.stat().st_size > 4 * 1024 * 1024:
                continue
            content = path.read_text(errors='replace')
            if self.device.lower() in content.lower():
                reports.append((path.resolve(), content))
        return reports

    def execute(self, op, args):
        if op not in FIELDS:
            raise QAError('unsupported', 'Operation is outside local feature-QA scope: ' + op)
        if op == 'input.text' and 'ref' in args:
            raise QAError('unsupported', 'input.text uses the focused field; tap a fresh ref first or use input.fill with a ref')
        if op in ('crashes.list', 'crashes.get'):
            reports = self.scoped_crashes()
            if args.get('app'):
                app = args['app']
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', app):
                    raise QAError('invalid_argument', 'Crash app filter requires a bundle ID')
                def matches_app(content):
                    try:
                        header, end = json.JSONDecoder().raw_decode(content.lstrip())
                        if header.get('bundleID') == app or header.get('bundleInfo', {}).get('CFBundleIdentifier') == app:
                            return True
                        rest = content.lstrip()[end:].lstrip()
                        body = json.loads(rest) if rest else {}
                        return body.get('bundleInfo', {}).get('CFBundleIdentifier') == app
                    except (ValueError, AttributeError):
                        match = re.search(r'^Identifier:\s*(\S+)\s*$', content, re.MULTILINE)
                        return bool(match and match.group(1) == app)
                reports = [(path, content) for path, content in reports if matches_app(content)]
            if op == 'crashes.list':
                return {'crashes': [{'id': str(path), 'name': path.name} for path, _ in reports[:int(args.get('limit', 50))]],
                        'app': args.get('app'), 'message': 'Matching scoped crash reports found' if reports else 'No matching app crash report found in available scoped reports',
                        'scope': 'Host diagnostic reports containing the exact selected simulator UUID; absence is not proof of no crash.'}
            selected = Path(args['id']).expanduser().resolve()
            for path, content in reports:
                if path == selected:
                    return {'id': str(path), 'text': content, 'simulator': self.device}
            raise QAError('invalid_argument', 'Crash ID must be a report scoped to this simulator from crashes.list.')
        if op == 'apps.list':
            raw = self.sim('listapps')
            try:
                apps = plistlib.loads(raw.encode())
            except plistlib.InvalidFileException:
                # simctl emits Apple's OpenStep plist, unsupported by plistlib.
                # Convert with macOS's installed plutil, never a shell parser.
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.plist', delete=False) as handle:
                    handle.write(raw)
                    path = Path(handle.name)
                try:
                    apps = json.loads(run(['plutil', '-convert', 'json', '-o', '-', str(path)]))
                finally:
                    path.unlink(missing_ok=True)
            return {'apps': apps}
        if op == 'apps.launch':
            app = args['app']
            return {'output': self.sim('launch', app)}
        if op == 'apps.foreground' and not args.get('app'):
            listing = self.execute('apps.list', {})
            apps = listing.get('apps', listing.get('installedApps', {}))
            if isinstance(apps, dict):
                candidates = list(apps)
            elif isinstance(apps, list):
                candidates = [item.get('bundleIdentifier') or item.get('bundleID') or item.get('bundleId') for item in apps if isinstance(item, dict)]
            else:
                raise QAError('driver_error', 'Apple app inventory has an unrecognized shape.')
            candidates = sorted({value for value in candidates if isinstance(value, str) and value and not value.startswith('org.apppilot.')})
            if not candidates or len(candidates) > 256:
                raise QAError('unsupported', 'Foreground discovery requires1..256 installed candidates; pass app to check a specific bundle ID.')
            return self.native(op, dict(args, candidate_apps=candidates))
        if op == 'apps.terminate':
            return {'output': self.sim('terminate', args['app'])}
        if op == 'open_url':
            return {'output': self.sim('openurl', args['url'])}
        if op.startswith('location.'):
            if op.endswith('clear'):
                return {'output': self.sim('location', 'clear')}
            latitude, longitude = float(args['latitude']), float(args['longitude'])
            if not math.isfinite(latitude) or not math.isfinite(longitude) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
                raise QAError('invalid_argument', 'Latitude/longitude outside valid range.')
            return {'output': self.sim('location', 'set', f'{latitude},{longitude}')}
        if op == 'clipboard.get':
            return {'text': self.sim('pbpaste')}
        if op == 'screen.screenshot':
            path = Path(args['path']).expanduser().absolute()
            image_format = str(args.get('format', 'png')).lower()
            if image_format == 'jpg':
                image_format = 'jpeg'
            if image_format not in ('png', 'jpeg'):
                raise QAError('invalid_argument', 'Screenshot format must be png or jpeg.')
            suffixes = ('.png',) if image_format == 'png' else ('.jpg', '.jpeg')
            if path.suffix.lower() not in suffixes:
                raise QAError('invalid_argument', 'Screenshot extension must match requested format.')
            if path.exists():
                raise QAError('invalid_argument', 'Refusing to overwrite existing screenshot.')
            transformed = image_format == 'jpeg' or any(key in args for key in ('clip', 'scale', 'max_size', 'maxSize', 'quality'))
            if transformed:
                options = dict(args, format=image_format)
                if 'maxSize' in options:
                    options['max_size'] = options.pop('maxSize')
                if 'scale' in options and (isinstance(options['scale'], bool) or not isinstance(options['scale'], (int, float)) or not math.isfinite(options['scale']) or not 0 < options['scale'] <= 1):
                    raise QAError('invalid_argument', 'Screenshot scale must be finite and (0,1].')
                for key, low, high in (('quality', 1, 100), ('max_size', 1, 100000)):
                    if key in options and (isinstance(options[key], bool) or not isinstance(options[key], int) or not low <= options[key] <= high):
                        raise QAError('invalid_argument', key + ' outside supported integer range.')
                if 'clip' in options:
                    clip = options['clip']
                    if isinstance(clip, str):
                        try:
                            clip = [float(value) for value in clip.split(',')]
                        except ValueError:
                            raise QAError('invalid_argument', 'clip must be x,y,width,height.')
                    if not isinstance(clip, list) or len(clip) != 4 or any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in clip) or clip[0] < 0 or clip[1] < 0 or clip[2] <= 0 or clip[3] <= 0:
                        raise QAError('invalid_argument', 'clip must be four finite screen-point values with positive size.')
                    options['clip'] = clip
                result = self.native(op, options)
                try:
                    data = base64.b64decode(result.get('data_base64', ''), validate=True)
                except (ValueError, binascii.Error) as error:
                    raise QAError('driver_error', 'Native screenshot returned invalid image encoding.') from error
                valid = data.startswith(b'\x89PNG\r\n\x1a\n') if image_format == 'png' else data.startswith(b'\xff\xd8\xff') and data.endswith(b'\xff\xd9')
                if not valid:
                    raise QAError('driver_error', 'Native screenshot data does not match requested image format.')
                saved = write_artifact(path, data)
                return dict({key: value for key, value in result.items() if key != 'data_base64'}, path=saved)
            with tempfile.TemporaryDirectory(prefix='app-pilot-capture-') as temporary:
                capture = Path(temporary) / 'screen.png'
                self.sim('io', 'screenshot', capture)
                if not capture.is_file() or not capture.stat().st_size:
                    raise QAError('driver_error', 'Capture produced no nonempty screenshot')
                data = capture.read_bytes()
                if not data.startswith(b'\x89PNG\r\n\x1a\n'):
                    raise QAError('driver_error', 'Screenshot file is not a PNG')
                write_artifact(path, data)
            if not path.is_file() or not path.stat().st_size:
                raise QAError('driver_error', 'Capture produced no nonempty screenshot file.')
            with path.open('rb') as image:
                if image.read(8) != b'\x89PNG\r\n\x1a\n':
                    raise QAError('driver_error', 'Screenshot file is not a PNG.')
            return {'path': str(path)}
        if op == 'logs.get':
            seconds = max(1, min(int(args.get('seconds', 60)), 3600))
            if args.get('filters') or args.get('filter'):
                raise QAError('unsupported', 'Use app=BUNDLE_ID for scoped simulator logs; arbitrary filters are not silently ignored')
            if args.get('app'):
                from .metadata import app_info
                info = app_info(self, 'ios-sim:' + self.device, args['app'])
                executable = info.get('executable')
                if not isinstance(executable, str) or not executable or '/' in executable:
                    raise QAError('metadata_unavailable', 'Cannot safely scope logs without the app executable name')
                predicate = 'process == ' + json.dumps(executable, ensure_ascii=False)
                output = self.sim('spawn', 'log', 'show', '--last', f'{seconds}s', '--style', 'json', '--predicate', predicate, '--info', '--debug')
                try:
                    records = json.loads(output)
                except ValueError as error:
                    raise QAError('driver_error', 'Simulator log command did not return JSON') from error
                if not isinstance(records, list):
                    raise QAError('driver_error', 'Simulator log response is not a record array')
                records = records[-int(args.get('limit', 200)):]
                return {'records': records, 'app': args['app'], 'process': executable,
                        'scope': 'Selected simulator and executable only; extension/XPC processes are not included',
                        'message': 'Matching app logs found' if records else 'No app logs found in the requested time window'}
            output = self.sim('spawn', 'log', 'show', '--last', f'{seconds}s', '--style', 'compact')
            return {'text': '\n'.join(output.splitlines()[-max(1, min(int(args.get('limit', 200)), 10000)):]), 'scope': 'Selected simulator system logs; no app filter supplied'}
        if op == 'ui.pinch' and 'scale' not in args:
            raise QAError('invalid_argument', 'Pinch requires an explicit scale.')
        if op == 'ui.pinch' and any(key in args for key in ('x', 'y')):
            raise QAError('unsupported', 'Pinch currently targets an app or element ref; arbitrary center coordinates are not implemented.')
        if op in UI_OPS or op in ('orientation.get', 'orientation.set', 'clipboard.set'):
            return self.native(op, args)
        raise QAError('unsupported', 'Unknown iOS operation: ' + op)
