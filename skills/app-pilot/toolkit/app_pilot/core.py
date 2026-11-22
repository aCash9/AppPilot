"""Shared process, evidence and request handling. Python standard library only."""
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import shutil
import sys
import signal
import re
import time
from contextvars import ContextVar
from contextlib import contextmanager

_deadline = ContextVar('app_pilot_deadline', default=None)


@contextmanager
def process_deadline(seconds):
    limit = time.monotonic() + seconds
    existing = _deadline.get()
    token = _deadline.set(min(existing, limit) if existing is not None else limit)
    try:
        yield
    finally:
        _deadline.reset(token)


class QAError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details

    def as_dict(self):
        result = {'code': self.code, 'message': self.message}
        if self.details is not None:
            result['details'] = self.details
        return result


def run(argv, timeout=30, binary=False, phase_timeouts=None):
    """No shell interpolation, bounded execution and no success on failed commands."""
    if not argv or any(not isinstance(arg, (str, os.PathLike)) or '\0' in str(arg) for arg in argv):
        raise QAError('invalid_argument', 'Process arguments must be nonempty strings without NUL')
    limit = _deadline.get()
    if limit is not None:
        timeout = min(timeout, limit - time.monotonic())
        if timeout <= 0:
            raise QAError('timeout', 'Observation deadline reached before starting another command')
    argv = list(argv)
    if str(argv[0]) == 'adb' and shutil.which('adb') is None:
        sdk = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT')
        if sdk:
            root = Path(sdk)
        elif sys.platform == 'darwin':
            root = Path.home() / 'Library/Android/sdk'
        elif os.name == 'nt':
            root = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Android/Sdk'
        else:
            root = Path.home() / 'Android/Sdk'
        candidate = root / 'platform-tools' / ('adb.exe' if os.name == 'nt' else 'adb')
        if candidate.is_file():
            argv[0] = str(candidate)
    if phase_timeouts is not None and (not isinstance(phase_timeouts, dict) or not phase_timeouts or
            any(not isinstance(key, str) or isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0 for key, value in phase_timeouts.items())):
        raise QAError('invalid_argument', 'Phase budgets must be positive finite seconds')
    phase = 'startup'
    seen_markers = 0
    phase_started = time.monotonic()
    overall_deadline = phase_started + timeout
    phase_deadline = phase_started + (phase_timeouts or {}).get(phase, timeout)
    partial_stdout = b''
    process = None
    def terminate_owned_process():
        if process is None:
            return
        try:
            if os.name == 'posix':
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        try:
            process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            process.stdout.close()
            process.stderr.close()
    try:
        process = subprocess.Popen([str(arg) for arg in argv], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=(os.name == 'posix'))
        if not phase_timeouts:
            stdout, stderr = process.communicate(timeout=timeout)
        else:
            while True:
                remaining = min(overall_deadline, phase_deadline) - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout, output=partial_stdout)
                try:
                    stdout, stderr = process.communicate(timeout=min(.1, remaining))
                    break
                except subprocess.TimeoutExpired as pending:
                    partial_stdout = pending.stdout or b''
                    markers = re.findall(rb'(?m)^APP_PILOT_PHASE:([a-z_]+)\r?\n', partial_stdout)
                    for marker in markers[seen_markers:]:
                        name = marker.decode('ascii')
                        if name in phase_timeouts:
                            phase = name
                            phase_started = time.monotonic()
                            phase_deadline = phase_started + phase_timeouts[name]
                    seen_markers = len(markers)
    except FileNotFoundError:
        raise QAError('tool_missing', 'Required host tool is missing: ' + Path(argv[0]).name)
    except subprocess.TimeoutExpired as error:
        timed_out_at = time.monotonic()
        terminate_owned_process()
        # Retain only helper phase markers on timeouts, without retaining UI values.
        markers = []
        if Path(argv[0]).name == 'xcodebuild' or phase_timeouts:
            markers = [line for line in (error.stdout or b'').decode('utf-8', 'replace').splitlines()
                       if line.startswith(('APP_PILOT_PROGRESS:', 'APP_PILOT_PHASE:'))][-5:]
        details = {'native_progress': markers} if markers else {}
        if phase_timeouts:
            progress = re.findall(rb'(?m)^APP_PILOT_WAIT: attempts=(\d+) matches=(\d+) complete=(true|false) present=(true|false) visible=(true|false)\r?$', error.stdout or b'')
            if progress:
                attempts, matches, complete, present, visible = progress[-1]
                details['wait_progress'] = dict(attempts=int(attempts), match_count=int(matches),
                                                inspection_complete=complete == b'true', in_viewport=present == b'true',
                                                hittable=visible == b'true')
            details.update(phase=phase, phase_elapsed_ms=round((timed_out_at - phase_started) * 1000),
                           budget_seconds=phase_timeouts.get(phase), deadline='overall' if timed_out_at >= overall_deadline else 'phase')
        raise QAError('timeout', Path(argv[0]).name + ' exceeded its execution time limit; inspect target state before retrying', details or None)
    except KeyboardInterrupt:
        terminate_owned_process()
        raise
    except OSError as error:
        raise QAError('process_error', str(error))
    if process.returncode:
        # Never echo the argument list: it can contain test credentials or text.
        raise QAError('command_failed', Path(argv[0]).name + ' exited unsuccessfully',
                      {'exit_code': process.returncode, 'stderr': stderr.decode('utf-8', 'replace')[-4000:],
                       'stdout': stdout.decode('utf-8', 'replace')[-65536:] if not binary else ''})
    if len(stdout) > 32 * 1024 * 1024:
        raise QAError('output_limit', 'Command output exceeded 32 MiB; use a bounded collection or output artifact')
    return stdout if binary else stdout.decode('utf-8', 'replace')


def write_artifact(path, data):
    path = Path(path).expanduser().absolute()
    if not isinstance(data, bytes) or not data:
        raise QAError('invalid_artifact', 'Evidence is empty or not binary data')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise QAError('artifact_exists', 'Refusing to replace existing evidence: ' + str(path))
    try:
        with os.fdopen(descriptor, 'wb') as output:
            output.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return str(path)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix='.qa-')
    try:
        with os.fdopen(descriptor, 'w') as output:
            json.dump(value, output, allow_nan=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


# Operations needed for local emulator feature QA.
FIELDS = {
    'device.info': (),
    'apps.list': (), 'apps.foreground': (), 'apps.launch': ('app',), 'apps.terminate': ('app',),
    'ui.tree': (), 'ui.screen': (), 'ui.tap': (), 'ui.double_tap': (), 'ui.long_press': (),
    'ui.drag': (), 'ui.swipe': (), 'ui.pinch': (), 'ui.gesture': ('actions',),
    'screen.size': (), 'screen.screenshot': ('path',),
    'input.text': ('text',), 'input.fill': ('text',), 'input.button': ('button',), 'input.keys': ('keys',),
    'keyboard.status': (), 'keyboard.hide': (),
    'clipboard.get': (), 'clipboard.set': ('text',),
    'orientation.get': (), 'orientation.set': ('orientation',),
    'location.set': ('latitude', 'longitude'), 'location.clear': (),
    'open_url': ('url',), 'logs.get': (), 'crashes.list': (), 'crashes.get': ('id',),
    'helper.status': (), 'helper.install': ('path',), 'helper.uninstall': (),
}


def _number(value, minimum, maximum, name, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise QAError('invalid_argument', name + ' must be a finite number')
    if integer and not isinstance(value, int):
        raise QAError('invalid_argument', name + ' must be an integer')
    if not minimum <= value <= maximum:
        raise QAError('invalid_argument', '%s must be between %s and %s' % (name, minimum, maximum))


def validate_request(operation, args):
    if operation not in FIELDS:
        raise QAError('unknown_operation', 'Unknown operation: ' + operation)
    if not isinstance(args, dict) or any(not isinstance(key, str) for key in args):
        raise QAError('invalid_argument', 'args must be a JSON object with string keys')
    for key in FIELDS[operation]:
        if key not in args:
            raise QAError('invalid_argument', operation + ' requires ' + key)
    for key in ('app', 'path', 'remote', 'text', 'button', 'url', 'id', 'expression', 'selector', 'identifier'):
        if key in args and (not isinstance(args[key], str) or '\0' in args[key]):
            raise QAError('invalid_argument', key + ' must be text without NUL')
    for key in ('app', 'path', 'button', 'url', 'id'):
        if key in args and not args[key]:
            raise QAError('invalid_argument', key + ' cannot be empty')
    if operation == 'location.set':
        _number(args['latitude'], -90, 90, 'latitude')
        _number(args['longitude'], -180, 180, 'longitude')
    for key in ('x', 'y', 'x1', 'y1', 'x2', 'y2'):
        if key in args:
            _number(args[key], 0, 100000, key, integer=True)
    for key, bounds in {'duration_ms': (1, 10000), 'hold_ms': (0, 10000), 'seconds': (1, 3600),
                        'limit': (1, 10000), 'distance': (1, 100000), 'quality': (1, 100)}.items():
        if key in args:
            _number(args[key], *bounds, key, integer=True)
    if operation in ('ui.tap', 'ui.double_tap', 'ui.long_press'):
        if 'ref' not in args and not all(key in args for key in ('x', 'y')):
            raise QAError('invalid_argument', 'Provide a ref or paired integer x and y')
    if 'ref' in args and (not isinstance(args['ref'], str) or not args['ref']):
        raise QAError('invalid_argument', 'ref must be nonempty text')
    if operation == 'ui.drag' and not all(key in args for key in ('x1', 'y1', 'x2', 'y2')) and not all(key in args for key in ('from_ref', 'to_ref')):
        raise QAError('invalid_argument', 'Drag requires both endpoints as coordinates or refs')
    if operation == 'ui.swipe' and 'direction' not in args and not all(key in args for key in ('x1', 'y1', 'x2', 'y2')):
        raise QAError('invalid_argument', 'Swipe requires direction or paired endpoints')
    if operation == 'ui.swipe' and 'direction' in args and args['direction'] not in ('up', 'down', 'left', 'right'):
        raise QAError('invalid_argument', 'Swipe direction must be up, down, left or right')
    if operation == 'orientation.set' and args['orientation'] not in ('portrait', 'landscape', 'landscape-left', 'landscape-right', 'portrait-upside-down'):
        raise QAError('invalid_argument', 'Unknown orientation')
    if operation == 'ui.screen' and 'exact' in args and not isinstance(args['exact'], bool):
        raise QAError('invalid_argument', 'exact must be a boolean')
    if 'submit' in args and not isinstance(args['submit'], bool):
        raise QAError('invalid_argument', 'submit must be a boolean')
    if 'allow_custom_scheme' in args and not isinstance(args['allow_custom_scheme'], bool):
        raise QAError('invalid_argument', 'allow_custom_scheme must be a boolean')
    if operation == 'open_url':
        from urllib.parse import urlsplit
        value = urlsplit(args['url'])
        if value.scheme not in ('http', 'https') and not args.get('allow_custom_scheme', False):
            raise QAError('invalid_argument', 'Custom URL schemes require allow_custom_scheme=true')
    if operation == 'ui.gesture':
        if not isinstance(args['actions'], list) or not 1 <= len(args['actions']) <= 1000:
            raise QAError('invalid_argument', 'Gesture requires a bounded nonempty actions array')
        duration = 0
        active = set()
        for action in args['actions']:
            if not isinstance(action, dict):
                raise QAError('invalid_argument', 'Each gesture action must be an object')
            kind = action.get('type', action.get('action'))
            pointer = action.get('pointer', action.get('pointer_id', 0))
            _number(pointer, 0, 9, 'pointer', integer=True)
            if kind in ('down', 'press'):
                if pointer in active:
                    raise QAError('invalid_argument', 'Pointer is already pressed')
                active.add(pointer)
            elif kind in ('move',):
                if pointer not in active:
                    raise QAError('invalid_argument', 'Pointer must be pressed before moving')
            elif kind in ('up', 'release'):
                if pointer not in active:
                    raise QAError('invalid_argument', 'Pointer must be pressed before releasing')
                active.remove(pointer)
            elif kind not in ('pause', 'wait'):
                raise QAError('invalid_argument', 'Unknown gesture action type')
            action['type'] = 'wait' if kind == 'pause' else kind
            action['pointer'] = pointer
            if kind not in ('pause', 'wait', 'up', 'release'):
                for coordinate in ('x', 'y'):
                    if coordinate not in action:
                        raise QAError('invalid_argument', 'Pointer action requires x and y')
                    _number(action[coordinate], 0, 100000, coordinate)
            milliseconds = action.get('duration_ms', action.get('duration', 0) * 1000)
            _number(milliseconds, 0, 10000, 'gesture duration_ms')
            duration += milliseconds
        if active or duration > 60000:
            raise QAError('invalid_argument', 'All pointers must be released and total gesture duration must be at most 60000 ms')
    return args


def validate_batch(steps):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 100:
        raise QAError('invalid_batch', 'Batch requires 1–100 steps')
    delay = 0
    for step in steps:
        if not isinstance(step, dict) or set(step) - {'operation', 'args', 'delay_ms'}:
            raise QAError('invalid_batch', 'Each step contains operation, args and optional delay_ms; the selected emulator is shared')
        if set(step) == {'delay_ms'}:
            _number(step['delay_ms'], 0, 10000, 'delay_ms', integer=True)
            delay += step['delay_ms']
            continue
        if 'operation' not in step or not isinstance(step['operation'], str):
            raise QAError('invalid_batch', 'Each step requires an operation name')
        validate_request(step['operation'], step.get('args', {}))
        _number(step.get('delay_ms', 0), 0, 10000, 'delay_ms', integer=True)
        delay += step.get('delay_ms', 0)
    if delay > 60000:
        raise QAError('invalid_batch', 'Total delay exceeds 60000 ms')
    return steps
