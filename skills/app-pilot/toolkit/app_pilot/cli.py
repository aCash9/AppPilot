"""One JSON interface for the project's independent mobile tools."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
import uuid
import subprocess
from .core import QAError, FIELDS, validate_request, validate_batch
from .paths import runtime_root, state_root, start_run, workspace_root

SKILL = Path(__file__).resolve().parents[2]


def emit(value):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), flush=True)


def emit_result(options, value):
    if getattr(options, 'output', None):
        from .core import write_artifact
        write_artifact(options.output, (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode())
    emit(value)


def observed_result(options, operation, args, value):
    journal = getattr(options, 'journal', None)
    if journal:
        try:
            note = journal.observe(operation, args, value)
        except (OSError, ValueError) as error:
            note = {'status': 'uncaptured', 'reason': str(error)}
        if note:
            options.navigation_metrics = {note['status']: 1}
            value = dict(value, navigation_memory=note)
    emit_result(options, {'ok': True, 'result': value})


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


def get_backend(device, run_dir=None):
    if not isinstance(device, str) or ':' not in device:
        raise QAError('invalid_device', 'Use an explicit device ID returned by devices')
    kind, identifier = device.split(':', 1)
    if kind not in ('android', 'ios-sim') or (kind == 'android' and not re.fullmatch(r'emulator-[0-9]+', identifier)) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}', identifier):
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
    if platform in ('all', 'android'):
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
    devices = [d for d in devices if (d.get('kind') == 'emulator' and d.get('state') == 'device') or (d.get('kind') == 'simulator' and d.get('state') == 'Booted')]
    return {'devices': devices, 'errors': errors}


def capability_report(platform):
    from . import android, ios
    mapping = {'android': android.CAPABILITIES, 'ios-sim': ios.CAPABILITIES_SIM}
    platforms = {}
    for name, declared in mapping.items():
        if platform != 'all' and platform != name:
            continue
        platforms[name] = {op: declared.get(op, {'supported': False, 'note': 'Not available; report the affected check as blocked'}) for op in FIELDS}
        if name == 'ios-sim':
            platforms[name]['device.info'] = {'supported': True, 'note': 'Selected simulator metadata'}
    return {'platforms': platforms, 'validation': 'Implementation declarations do not prove a feature passed; inspect runtime evidence'}



def execute_batch(backend, steps, timings=None):
    validate_batch(steps)
    results = []
    for index, step in enumerate(steps):
        started = time.monotonic_ns()
        delay = step.get('delay_ms', 0)
        if delay:
            time.sleep(delay / 1000)
        if 'operation' not in step:
            results.append({'index': index, 'ok': True, 'delay_ms': delay})
            if timings is not None:
                timings.append(('delay', 'completed', time.monotonic_ns() - started))
            continue
        try:
            value = dispatch(backend, getattr(backend, 'qa_device_id', None), step['operation'], step.get('args', {}))
            results.append({'index': index, 'ok': True, 'result': value})
        except QAError as error:
            results.append({'index': index, 'ok': False, 'error': error.as_dict()})
            return {'ok': False, 'steps': results, 'note': 'Earlier steps were not rolled back'}
        finally:
            if timings is not None:
                outcome = 'completed' if results and results[-1]['index'] == index and results[-1]['ok'] else 'incomplete'
                timings.append((step['operation'], outcome, time.monotonic_ns() - started))
    return {'ok': True, 'steps': results}


def dispatch(backend, device, operation, args):
    validate_request(operation, args)
    if operation == 'device.info' and isinstance(device, str) and device.startswith('ios-sim:'):
        from .core import run
        listing = json.loads(run(['xcrun', 'simctl', 'list', 'devices', '--json']))
        matches = [item for group in listing.get('devices', {}).values() for item in group if item.get('udid') == backend.device]
        if len(matches) != 1:
            raise QAError('device_missing', 'Selected simulator is not in the device inventory')
        return {'device': matches[0]}
    if operation == 'logs.get' and args.get('app') and isinstance(device, str) and device.startswith('android:'):
        args = dict(args)
        app = args.pop('app')
        if not isinstance(app, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', app):
            raise QAError('invalid_argument', 'Log scope requires an app package identifier')
        filters = args.get('filters', args.get('filter', []))
        if isinstance(filters, str):
            filters = [filters]
        if not isinstance(filters, list):
            raise QAError('invalid_argument', 'filters must be text or an array of expressions')
        args['filters'] = filters + ['process=' + app]
    result = backend.execute(operation, args)
    if operation in ('ui.tree', 'ui.screen'):
        from .observation import inspection_complete
        if not isinstance(result, dict) or not isinstance(result.get('elements'), list):
            raise QAError('driver_error', 'UI helper returned no elements array; this is not evidence of an empty tree')
        result.setdefault('tree_status', 'available' if result['elements'] or inspection_complete(result) else 'unavailable')
        result.setdefault('diagnostics', {'app': args.get('app'), 'element_count': len(result['elements']),
                                        'next_step': 'Inspect a screenshot and use a bounded wait/retry if no usable elements exist'})
    return result



def read_viewport(options, backend, arguments, selector=None):
    from .observation import observe
    from .core import process_deadline

    def read():
        tree = dispatch(backend, options.device, 'ui.screen', arguments)
        return observe(tree, selector) if selector else tree

    if options.device.startswith('ios-sim:'):
        from .visual_fallback import read_viewport as read_ios_viewport
        return read_ios_viewport(backend, options.device, arguments, read, options.timeout,
                                 options.semantic_budget, query=selector is not None)
    if selector:
        if not 0 < options.timeout <= 300:
            raise QAError('invalid_argument', 'timeout must be greater than zero and at most 300 seconds')
        with process_deadline(options.timeout):
            return read()
    return read()


def build_ios_helper(options):
    if sys.platform != 'darwin' or not shutil.which('xcodebuild'):
        raise QAError('tool_missing', 'Building the original iOS helper requires full Xcode on macOS')
    import importlib.util
    from .core import atomic_json, run
    root = options.output_dir.expanduser().absolute() if options.output_dir else runtime_root() / 'build/ios' / uuid.uuid4().hex
    if root.exists() and any(root.iterdir()):
        raise QAError('artifact_exists', 'Choose a new iOS helper output directory; existing builds are preserved')
    generator = SKILL / 'native/ios/project.py'
    spec = importlib.util.spec_from_file_location('qa_ios_project', generator)
    project = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(project)
    project.generate(root / 'project')
    command = ['xcodebuild', 'build-for-testing', '-project', str(root / 'project/AppPilot.xcodeproj'),
               '-scheme', 'AppPilot', '-destination', 'generic/platform=iOS Simulator',
               '-derivedDataPath', str(root / 'products')]
    command.append('CODE_SIGNING_ALLOWED=NO')
    run(command, timeout=600)
    products = root / 'products/Build/Products'
    configurations = sorted(products.glob('*.xctestrun'))
    if len(configurations) != 1:
        raise QAError('build_failed', 'Build did not produce one unambiguous XCTest configuration')
    state = state_root()
    value = {'xctestrun': str(configurations[0]), 'target': 'simulator', 'installed': False}
    atomic_json(state / 'ios-helper-simulator.json', value)
    return value


def parser():
    root = argparse.ArgumentParser(description='AppPilot — original platform tools; no external Python packages')
    root.add_argument('--version', action='version', version='app-pilot 0.1.0')
    commands = root.add_subparsers(dest='command', required=True)
    commands.add_parser('doctor', help='Read-only host prerequisites; no device contact')
    new_run = commands.add_parser('start-run', help='Create the app’s run and evidence directories under Documents/app-pilot')
    new_run.add_argument('--app-name', required=True)
    devices = commands.add_parser('devices', help='Discover local Android and iOS targets')
    devices.add_argument('--platform', choices=('all', 'android', 'ios'), default='all')
    capabilities = commands.add_parser('capabilities', help='Implemented and pending operation pairs')
    capabilities.add_argument('--platform', choices=('all', 'android', 'ios-sim'), default='all')
    call = commands.add_parser('call', help='Execute one operation and return JSON')
    call.add_argument('operation', choices=sorted(FIELDS))
    call.add_argument('--device')
    call.add_argument('--then-screen', action='store_true', help='iOS: perform one UI action and inspect the resulting viewport in one XCTest launch')
    call.add_argument('--output', type=Path)
    arguments = call.add_mutually_exclusive_group()
    arguments.add_argument('--args', help='Operation arguments as a JSON object')
    arguments.add_argument('--args-file', type=Path, help='UTF-8 JSON file; avoids shell quoting errors')
    app = commands.add_parser('check-app', help='Verify the developer-installed app without launching or installing it')
    app.add_argument('--device', required=True)
    app.add_argument('--app', required=True)
    info = commands.add_parser('app-info', help='Read installed version/build and available installation metadata')
    info.add_argument('--device', required=True); info.add_argument('--app', required=True)
    for name in ('ui-screen', 'ui-tree', 'screenshot', 'tap', 'type-text'):
        command = commands.add_parser(name, help='Convenience command; iOS coordinates are screen points, Android coordinates are pixels')
        command.add_argument('--device', required=True); command.add_argument('--app')
        if name in ('ui-screen', 'ui-tree'): command.add_argument('--output', type=Path, help='Save the complete final JSON result to a new file')
        if name == 'ui-screen':
            command.add_argument('--timeout', type=float, default=30, help='iOS overall inspection and capture deadline, in seconds')
            command.add_argument('--semantic-budget', type=float, default=5, help='Warm iOS read budget; cold sessions may use up to two thirds of --timeout')
        if name == 'screenshot': command.add_argument('--path', required=True)
        if name == 'type-text': command.add_argument('--text', required=True); command.add_argument('--submit', action='store_true')
        if name == 'tap':
            command.add_argument('--learn', metavar='NAME', help='Capture this authorized navigation tap')
            for flag in ('start-id', 'target-id', 'expected-id'):
                command.add_argument('--' + flag)
            command.add_argument('--ref'); command.add_argument('--x', type=int); command.add_argument('--y', type=int)
    for name in ('ui-query', 'wait-for-text', 'wait-for-element', 'wait-for-screen', 'assert-visible', 'assert-not-visible'):
        command = commands.add_parser(name, help='Semantic UI check with a bounded deadline; unavailable trees never prove absence')
        command.add_argument('--device', required=True); command.add_argument('--app')
        command.add_argument('--text'); command.add_argument('--identifier'); command.add_argument('--ref')
        command.add_argument('--exact', action='store_true')
        command.add_argument('--timeout', type=float, default=30, help='Overall seconds, including native helper startup; maximum 300')
        if name == 'ui-query':
            command.add_argument('--semantic-budget', type=float, default=5, help='Warm iOS read budget; cold sessions may use up to two thirds of --timeout')
        command.add_argument('--interval', type=float, default=1)
        command.add_argument('--output', type=Path)
    metrics = commands.add_parser('developer-metrics', help='Render the local command timeline for a run')
    metrics.add_argument('--run-dir', type=Path, required=True)
    metrics.add_argument('--output', type=Path)
    report = commands.add_parser('report', help='Render a Markdown report from recorded observations and context; no device contact')
    report.add_argument('--steps', type=Path, required=True); report.add_argument('--output', type=Path, required=True)
    report.add_argument('--feature', required=True)
    batch = commands.add_parser('batch', help='Execute a prevalidated JSON journey; stop on failure')
    batch.add_argument('--device')
    batch.add_argument('--file', required=True)
    build = commands.add_parser('build-android-helper', help='Compile our optional Android helper with installed SDK/JDK')
    build.add_argument('--sdk', type=Path, default=sdk_path())
    build.add_argument('--jdk', type=Path)
    build.add_argument('--output-dir', type=Path, default=runtime_root() / 'build/android')
    ios = commands.add_parser('build-ios-helper', help='Build our package-free XCTest helper; no device install')
    ios.add_argument('--output-dir', type=Path)
    end = commands.add_parser('end-run', help='Close the selected QA run’s iOS session')
    end.add_argument('--device', required=True)
    for name in ('learn-transition', 'recall-transition', 'list-transitions', 'save-observed-tap'):
        transition = commands.add_parser(name, help='Verify a single tap and its destination landmark')
        transition.add_argument('--device', required=True)
        transition.add_argument('--app', required=True)
        if name != 'list-transitions':
            transition.add_argument('--name', required=True)
            transition.add_argument('--timeout-ms', type=int, default=5000)
        if name == 'save-observed-tap':
            transition.add_argument('--receipt', required=True)
        if name in ('learn-transition', 'save-observed-tap'):
            for landmark in ('start', 'target', 'expected'):
                group = transition.add_mutually_exclusive_group(required=True)
                for key in ('identifier', 'text'):
                    group.add_argument('--' + landmark + '-' + key, dest=landmark,
                                       type=lambda value, key=key: (key, value))
    for name in ('share-route', 'find-route', 'recall-route', 'confirm-navigation'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--device', required=True)
        cmd.add_argument('--app', required=True)
        if name != 'confirm-navigation':
            cmd.add_argument('--project', type=Path, default=Path.cwd(), help='Root of the app checkout')
        if name in ('recall-route', 'share-route'):
            cmd.add_argument('--name', required=True)
        if name == 'find-route':
            cmd.add_argument('--goal', required=True)
        if name == 'share-route':
            cmd.add_argument('--via', nargs='+', required=True, help='Ordered locally verified navigation taps')
            cmd.add_argument('--alias', action='append', default=[])
            cmd.add_argument('--expectation')
            cmd.add_argument('--source')
        if name == 'recall-route':
            cmd.add_argument('--timeout-ms', type=int, default=5000)
        if name == 'confirm-navigation':
            cmd.add_argument('--receipt', required=True)
            cmd.add_argument('--expected-id', required=True)
    for command in commands.choices.values():
        if any(action.dest == 'device' for action in command._actions):
            command.add_argument('--step', type=int, help='One-based observation number in steps.json')
            command.add_argument('--run-dir', type=Path, help='Reuse the session for this start-run directory')
    return root


def device_command(options, run_dir, timings):
    def selected_backend():
        if run_dir:
            return get_backend(options.device, run_dir)
        return get_backend(options.device)
    if options.command in ('share-route', 'find-route', 'recall-route', 'confirm-navigation', 'save-observed-tap'):
        from . import catalog
        backend = selected_backend()
        if options.command == 'share-route':
            value = catalog.share(options)
            options.navigation_metrics = {'shared_routes': 1}
        elif options.command == 'find-route':
            value = catalog.find(options)
        elif options.command == 'recall-route':
            value = catalog.recall(backend, options, timings)
            options.navigation_metrics = dict(verified_taps=len(value['completed']), skipped_taps=value['skipped'],
                                              reached_destination=value['verified'])
        else:
            save = catalog.confirm if options.command == 'confirm-navigation' else catalog.save_observed
            value = save(backend, options, run_dir)
            options.navigation_metrics = {'learned_taps': int(value.get('memory_saved', False))}
        ok = value.get('verified', True)
        emit({'ok': ok, 'result': value})
        return 0 if ok else 2
    if options.command == 'tap':
        if options.learn:
            from .catalog import capture
            value = capture(selected_backend(), options, run_dir)
            options.navigation_metrics = {'learned_taps': int(value.get('memory_saved', False))}
            ok = value.get('verified') or bool(value.get('receipt'))
            emit({'ok': ok, 'result': value})
            return 0 if ok else 2
        if options.start_id or options.expected_id or options.target_id:
            raise QAError('invalid_argument', 'Navigation landmarks require --learn')
    if options.command == 'end-run':
        if not run_dir:
            raise QAError('invalid_argument', 'Pass the run directory to end-run')
        if options.device.startswith('ios-sim:'):
            value = selected_backend().close_session()
        else:
            value = {'closed': False}
        from .metrics import events_for, navigation_summary
        value['navigation_memory'] = navigation_summary(events_for(run_dir))
        emit({'ok': True, 'result': value})
        return 0
    if options.command in ('learn-transition', 'recall-transition', 'list-transitions'):
        from .transitions import list_transitions, run_transition
        if options.command == 'list-transitions':
            selected_backend()  # Validate the selected platform and device ID.
            emit({'ok': True, 'result': list_transitions(options.device, options.app)})
            return 0
        value = run_transition(selected_backend(), options.device, options)
        if options.command == 'learn-transition':
            options.navigation_metrics = {'learned_taps': int(value.get('memory_saved', False))}
        emit({'ok': value['verified'], 'result': value})
        return 0 if value['verified'] else 2
    if options.command == 'check-app':
        installed = selected_backend().execute('apps.list', {})
        apps = installed.get('apps', installed.get('packages', []))
        if isinstance(apps, dict):
            identifiers = set(apps)
        else:
            identifiers = {item if isinstance(item, str) else item.get('id', item.get('bundleIdentifier', '')) for item in apps}
        if options.app not in identifiers:
            raise QAError('app_not_installed', 'Ask the developer to install the new build on the selected emulator, then retry', {'app': options.app})
        emit({'ok': True, 'result': {'app': options.app, 'installed': True}})
        return 0
    if options.command == 'app-info':
        from .metadata import app_info
        emit({'ok': True, 'result': app_info(selected_backend(), options.device, options.app)})
        return 0
    if options.command in ('ui-screen', 'ui-tree', 'screenshot', 'tap', 'type-text'):
        operation = {'ui-screen': 'ui.screen', 'ui-tree': 'ui.tree', 'screenshot': 'screen.screenshot', 'tap': 'ui.tap', 'type-text': 'input.text'}[options.command]
        arguments = {key: getattr(options, key) for key in ('app', 'path', 'ref', 'x', 'y', 'text', 'submit') if getattr(options, key, None) is not None}
        validate_request(operation, arguments)
        backend = selected_backend()
        if options.command == 'ui-screen':
            value = read_viewport(options, backend, arguments)
        else:
            value = dispatch(backend, options.device, operation, arguments)
        observed_result(options, operation, arguments, value)
        return 0
    if options.command in ('ui-query', 'wait-for-text', 'wait-for-element', 'wait-for-screen', 'assert-visible', 'assert-not-visible'):
        from .observation import observe, wait_for
        selector = {key: getattr(options, key) for key in ('text', 'identifier', 'ref', 'exact')}
        observe({'elements': []}, selector)  # Reject an empty selector before target access.
        backend = selected_backend()
        if options.command == 'ui-query':
            arguments = {key: value for key, value in dict(selector, app=options.app).items() if value}
            value = read_viewport(options, backend, arguments, selector)
        else:
            mode = 'absent' if options.command == 'assert-not-visible' else 'present' if options.command == 'wait-for-element' else 'visible'
            value = wait_for(backend, selector, options.app, mode, options.timeout, options.interval)
        if (options.command == 'ui-query' and getattr(options, 'journal', None)
                and options.journal.previous.get('app') == options.app and value.get('tree_status') == 'available'):
            options.journal.next = options.journal.previous
        emit_result(options, {'ok': True, 'result': value})
        return 0
    if options.command == 'call':
        if options.args_file:
            if options.args_file.stat().st_size > 1024 * 1024:
                raise QAError('invalid_argument', 'Arguments file exceeds 1 MiB')
            arguments = json.loads(options.args_file.read_text(encoding='utf-8'))
        else:
            arguments = json.loads(options.args or '{}')
        validate_request(options.operation, arguments)
        backend = selected_backend()
        if options.output and options.output.exists():
            raise QAError('artifact_exists', 'Choose a new output file before running the action')
        if options.then_screen:
            if not options.device.startswith('ios-sim:'):
                raise QAError('unsupported', '--then-screen requires an iOS simulator')
            value = backend.native(options.operation, arguments, then_screen=True)
        else:
            value = dispatch(backend, options.device, options.operation, arguments)
        observed_result(options, options.operation, arguments, value)
        return 0
    if options.command == 'batch':
        path = Path(options.file)
        if path.stat().st_size > 1024 * 1024:
            raise QAError('invalid_batch', 'Batch input exceeds 1 MiB')
        steps = json.loads(path.read_text())
        validate_batch(steps)
        backend = selected_backend()
        backend.qa_device_id = options.device
        value = execute_batch(backend, steps, timings)
        emit(value)
        return 0 if value['ok'] else 2


def main(argv=None):
    started = time.monotonic_ns()
    instant = time.time_ns()
    metrics_dir = None
    timings = []
    outcome = "incomplete"
    try:
        options = parser().parse_args(argv)
        if options.command == 'start-run':
            emit({'ok': True, 'result': start_run(options.app_name)})
            return 0
        if options.command == 'doctor':
            emit({'ok': True, 'result': doctor()})
            return 0
        if options.command == 'devices':
            value = discover(options.platform)
            emit({'ok': not value['errors'] or bool(value['devices']), 'result': value})
            return 0 if not value['errors'] or value['devices'] else 2
        if options.command == 'capabilities':
            emit({'ok': True, 'result': capability_report(options.platform)})
            return 0
        if options.command == 'build-android-helper':
            import importlib.util
            path = SKILL / 'native/android/build.py'
            spec = importlib.util.spec_from_file_location('qa_android_build', path)
            build = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(build)
            jdk = options.jdk or (Path(os.environ['JAVA_HOME']) if os.environ.get('JAVA_HOME') else None)
            if jdk is None and sys.platform == 'darwin':
                from .core import run
                jdk = Path(run(['/usr/libexec/java_home'], timeout=10).strip())
            if jdk is None:
                raise QAError('setup_required', 'Set JAVA_HOME or provide --jdk for the Android helper build')
            artifact = build.build(options.sdk, jdk, options.output_dir)
            emit({'ok': True, 'result': {'apk': str(artifact), 'installed_on_device': False}})
            return 0
        if options.command == 'build-ios-helper':
            emit({'ok': True, 'result': build_ios_helper(options)})
            return 0
        if options.command == 'developer-metrics':
            from .metrics import render
            emit({'ok': True, 'result': render(options.run_dir, options.output)})
            return 0
        if options.command == 'report':
            from .reporting import generate_report
            emit({'ok': True, 'result': generate_report(options.steps, options.output, options.feature)})
            return 0
        if not options.device:
            raise QAError('device_required', 'Pass --device with the exact ID returned by devices')
        run_dir = options.run_dir or os.environ.get('APP_PILOT_RUN_DIR')
        if run_dir:
            run_dir = Path(run_dir).expanduser().resolve()
            if not (run_dir / 'evidence').is_dir():
                raise QAError('invalid_argument', 'Use the directory returned by start-run')
            metrics_dir = run_dir
        if options.step is not None and options.step < 1:
            raise QAError('invalid_argument', 'Use a positive observation number')
        if run_dir:
            from .tap_journal import Journal
            try:
                options.journal = Journal(run_dir, options.device)
            except (OSError, ValueError) as error:
                print('Navigation capture unavailable: ' + str(error), file=sys.stderr)
        code = device_command(options, run_dir, timings)
        if code == 0:
            outcome = 'completed'
        elif options.command in ('learn-transition', 'recall-transition', 'recall-route', 'confirm-navigation'):
            outcome = 'unverified'
        return code
    except QAError as error:
        emit({'ok': False, 'error': error.as_dict()})
        return 2
    except json.JSONDecodeError as error:
        emit({'ok': False, 'error': {'code': 'invalid_json', 'message': 'Invalid JSON at line %s, column %s. Use call --args-file for complex text; do not guess shell escaping.' % (error.lineno, error.colno)}})
        return 2
    except (ValueError, OSError, TypeError) as error:
        emit({'ok': False, 'error': {'code': 'invalid_request', 'message': str(error)}})
        return 2
    except (RuntimeError, subprocess.SubprocessError) as error:
        emit({'ok': False, 'error': {'code': 'build_failed', 'message': str(error)}})
        return 2
    except KeyboardInterrupt:
        emit({'ok': False, 'error': {'code': 'interrupted', 'message': 'Command interrupted; inspect target state before retrying'}})
        return 130

    finally:
        if metrics_dir is not None:
            if getattr(options, 'journal', None):
                try:
                    options.journal.finish()
                except (OSError, ValueError) as error:
                    print('Navigation capture unavailable: ' + str(error), file=sys.stderr)
            from .metrics import record
            try:
                record(metrics_dir, options, instant, time.monotonic_ns() - started, outcome, timings)
            except OSError as error:
                print('AppPilot could not save command timing: ' + str(error), file=sys.stderr)


if __name__ == '__main__':
    raise SystemExit(main())
