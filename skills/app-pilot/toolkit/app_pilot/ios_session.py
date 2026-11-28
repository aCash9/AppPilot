"""Bounded XCTest mailbox for explicitly selected local QA runs."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from .core import QAError, atomic_json, _deadline

_POLL = .05
_IDLE_SECONDS = 300
_RESULT_LIMIT = 32 * 1024 * 1024


def _read(path):
    try:
        with path.open('rb') as handle:
            contents = handle.read(_RESULT_LIMIT + 1)
    except FileNotFoundError:
        return None
    if len(contents) > _RESULT_LIMIT:
        raise QAError('output_limit', 'XCTest mailbox response exceeds 32 MiB')
    return json.loads(contents)


@contextmanager
def _lock(root, deadline):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(root / 'lock', os.O_CREAT | os.O_RDWR, 0o600)
    try:
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise QAError('session_busy', 'Another command is using the iOS runner for this run')
                time.sleep(_POLL)
        yield
    finally:
        os.close(descriptor)


def mark_stop(mailbox):
    try:
        descriptor = os.open(mailbox / 'stop', os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return
    os.close(descriptor)


class IOSSession:
    def __init__(self, run_dir, device):
        device_key = hashlib.sha256(device.encode()).hexdigest()[:20]
        self.root = Path(run_dir).resolve() / '.ios-runner' / device_key
        if self.root.resolve() != self.root:
            raise QAError('invalid_session', 'iOS session directory cannot redirect through a symlink')

    def _mailbox(self, active):
        name = active.get('generation') if isinstance(active, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r'runner-[a-z0-9_]{8}', name):
            raise QAError('invalid_session', 'Invalid iOS runner directory in session metadata')
        mailbox = self.root / name
        if mailbox.resolve() != mailbox or not mailbox.is_dir():
            raise QAError('invalid_session', 'iOS runner directory must be inside the selected session')
        return mailbox

    def _current(self):
        active = _read(self.root / 'active.json')
        if active is None:
            return None
        return self._mailbox(active)

    def ready(self, source):
        active = _read(self.root / 'active.json')
        if active is None:
            return False
        mailbox = self._mailbox(active)
        if active.get('source') != str(source):
            return False
        return ((mailbox / 'ready').exists() and not (mailbox / 'request.json').exists()
                and not (mailbox / 'stop').exists() and not (mailbox / 'exited.json').exists())

    def _retire(self, mailbox):
        mailbox = self._mailbox({'generation': mailbox.name})
        if not (mailbox / 'exited.json').exists():
            mark_stop(mailbox)
            deadline = time.monotonic() + 4
            while not (mailbox / 'exited.json').exists():
                if time.monotonic() >= deadline:
                    raise QAError('session_cleanup_failed', 'XCTest runner exit could not be verified')
                time.sleep(_POLL)
        (self.root / 'active.json').unlink(missing_ok=True)
        shutil.rmtree(mailbox)

    def close(self):
        if not self.root.is_dir():
            return {'closed': False}
        with _lock(self.root, time.monotonic() + 5):
            mailbox = self._current()
            if mailbox is None:
                return {'closed': False}
            was_running = not (mailbox / 'exited.json').exists()
            self._retire(mailbox)
            return {'closed': was_running}

    def _start(self, source, launch):
        mailbox = Path(tempfile.mkdtemp(dir=self.root, prefix='runner-'))
        config = None
        try:
            argv, config = launch(str(mailbox))
            atomic_json(self.root / 'active.json', {'generation': mailbox.name, 'source': str(source)})
            supervisor = subprocess.Popen(
                [sys.executable, '-m', 'app_pilot.ios_session', str(mailbox), str(config), *argv],
                cwd=Path(__file__).resolve().parents[1],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
            threading.Thread(target=supervisor.wait, daemon=True).start()
            return mailbox
        except BaseException:
            if config is not None:
                config.unlink(missing_ok=True)
            (self.root / 'active.json').unlink(missing_ok=True)
            shutil.rmtree(mailbox)
            raise

    def execute(self, source, launch, request, timeout, phase_timeouts):
        started = time.monotonic()
        outer = _deadline.get()
        deadline = min(started + timeout, outer) if outer is not None else started + timeout
        with _lock(self.root, deadline):
            mailbox = self._current()
            if mailbox is not None:
                active = _read(self.root / 'active.json')
                # A request left by an interrupted client is never replayed.
                if (active['source'] != str(source) or (mailbox / 'exited.json').exists()
                        or (mailbox / 'stop').exists() or (mailbox / 'request.json').exists()):
                    self._retire(mailbox)
                    mailbox = None
            if time.monotonic() >= deadline:
                raise QAError('timeout', 'XCTest observation deadline reached before dispatch')
            mailbox = mailbox or self._start(source, launch)
            request_path = mailbox / 'request.json'
            result_path = mailbox / 'result.json'
            progress_path = mailbox / 'progress.json'
            identifier = uuid.uuid4().hex
            phase = 'startup' if not (mailbox / 'ready').exists() else 'runner'
            phase_started = time.monotonic()
            progress = None
            phase_timeouts = phase_timeouts or {}
            phase_deadline = phase_started + phase_timeouts.get(phase, timeout)
            try:
                atomic_json(request_path, {'id': identifier, 'request': request,
                                           'timeout_seconds': max(0, deadline - time.monotonic())})
                while True:
                    update = _read(progress_path)
                    if update is not None and update['id'] == identifier and update != progress:
                        if progress is None or update['phase_serial'] != progress['phase_serial']:
                            phase = update['phase']
                            phase_started = time.monotonic()
                            phase_deadline = phase_started + phase_timeouts.get(phase, timeout)
                        progress = update
                    now = time.monotonic()
                    if now >= min(deadline, phase_deadline):
                        details = {'phase': phase, 'phase_elapsed_ms': round((now - phase_started) * 1000),
                                   'deadline': 'overall' if now >= deadline else 'phase',
                                   'native_progress': ['APP_PILOT_PHASE:' + phase]}
                        if progress and 'wait_progress' in progress:
                            details['wait_progress'] = progress['wait_progress']
                        raise QAError('timeout', 'XCTest runner exceeded its request deadline', details)
                    result = _read(result_path)
                    if result is not None and result['id'] == identifier:
                        if not isinstance(result['result'], dict):
                            raise QAError('driver_error', 'Native helper result must be an object')
                        return result['result']
                    exited = _read(mailbox / 'exited.json')
                    if exited is not None:
                        raise QAError('command_failed', 'Persistent XCTest runner exited before returning a response. Rebuild the iOS helper if needed.',
                                      {'phase': phase, **exited})
                    time.sleep(min(_POLL, min(deadline, phase_deadline) - now))
            except BaseException:
                # Fence ambiguous outcomes before clearing the matching request.
                mark_stop(mailbox)
                raise
            finally:
                for path in (request_path, result_path, progress_path):
                    path.unlink(missing_ok=True)


def _supervise(mailbox, config, argv):
    process = None
    exit_code = None
    reason = 'startup_failed'
    try:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
        idle_deadline = time.monotonic() + _IDLE_SECONDS
        request_id = None
        request_deadline = None
        while True:
            exit_code = process.poll()
            if exit_code is not None:
                reason = 'xctest_exit'
                break
            if (mailbox / 'stop').exists():
                reason = 'stopped'
                break
            now = time.monotonic()
            request = _read(mailbox / 'request.json')
            if request is not None and not (mailbox / 'result.json').exists():
                # macOS Python 3.9 monotonic epochs can differ between CLI processes.
                if request['id'] != request_id:
                    request_id = request['id']
                    request_deadline = now + request['timeout_seconds']
                if now >= request_deadline:
                    reason = 'request_deadline'
                    mark_stop(mailbox)
                    break
                idle_deadline = now + _IDLE_SECONDS
            if now >= idle_deadline:
                reason = 'idle_expiration'
                mark_stop(mailbox)
                break
            time.sleep(_POLL)
    finally:
        if process is not None and process.poll() is None:
            try:
                exit_code = process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                exit_code = process.wait(timeout=2)
        config.unlink(missing_ok=True)
        atomic_json(mailbox / 'exited.json', {'exit_code': exit_code, 'reason': reason})


if __name__ == '__main__':
    _supervise(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:])
