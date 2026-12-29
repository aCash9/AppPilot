"""Bounded wired XCTest session. Only read operations may be polled."""
import json
import os
from pathlib import Path
import plistlib
import signal
import subprocess
import tempfile
import time
import uuid

from .core import QAError, atomic_json, process_deadline, run


class WiredRunner:
    def __init__(self, device, root, source, plan):
        self.sequence = 0
        self.process = None
        self.failed = False
        self.folder = tempfile.TemporaryDirectory(dir=root)
        self.local = Path(self.folder.name)
        token = str(uuid.uuid4())
        self.remote = 'Library/Caches/' + token + '/'
        target = plan['AppPilotTests']
        target['EnvironmentVariables']['APP_PILOT_PHONE_SESSION'] = token
        self.domain = ['--device', device, '--domain-type', 'appDataContainer',
                       '--domain-identifier', target['TestHostBundleIdentifier'], '-q']
        self.file = tempfile.NamedTemporaryFile(dir=source.parent, suffix='.xctestrun')
        try:
            plistlib.dump(plan, self.file)
            self.file.flush()
            with (self.local/'runner.log').open('wb') as log:
                self.process = subprocess.Popen([
                    'xcodebuild', 'test-without-building', '-xctestrun', self.file.name,
                    '-destination', 'platform=iOS,id='+device, '-destination-timeout', '20',
                    '-parallel-testing-enabled', 'NO', '-test-timeouts-enabled', 'NO',
                    '-only-testing:AppPilotTests/AppPilotTests/testCommand',
                    '-resultBundlePath', self.local/'phone.xcresult'],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        except BaseException:
            self.close()
            raise

    def send(self, op, args):
        self.sequence += 1
        path = self.local/f'request-{self.sequence}.json'
        atomic_json(path, dict(sequence=self.sequence, expires=time.time()+12, request=dict(op=op, args=args)))
        run(['xcrun','devicectl','device','copy','to',*self.domain,
             '--source',path,'--destination',self.remote+path.name], timeout=10)

    def receive(self, seconds):
        path = self.local/'response.json'
        end = time.monotonic()+seconds
        with process_deadline(seconds):
            while time.monotonic() < end:
                if self.process.poll() is not None:
                    log = (self.local/'runner.log').read_text(errors='replace')
                    if 'profile has not been explicitly trusted' in log:
                        raise QAError('runner_not_trusted', 'Check the signed AppPilot developer profile')
                    raise QAError('runner_exited', 'XCTest exited. Check phone lock, connection and signing before inspecting again')
                path.unlink(missing_ok=True)
                try:
                    run(['xcrun','devicectl','device','copy','from',*self.domain,
                         '--source',self.remote+'result.json','--destination',path], timeout=10)
                except QAError as error:
                    if error.code != 'command_failed':
                        raise
                    time.sleep(.15)
                    continue
                reply = json.loads(path.read_bytes())
                if reply.get('sequence') == self.sequence:
                    return reply
                time.sleep(.1)
        raise QAError('timeout', 'No matching iPhone response. Inspect before further input')

    def request(self, op, args):
        if self.failed:
            raise QAError('runner_closed', 'Finish and start a fresh observation session')
        try:
            if self.process.poll() is not None:
                raise QAError('runner_exited', 'The phone session ended. Finish and inspect in a new session')
            try:
                self.send(op, args)
            except QAError as error:
                # USB can lose its acknowledgement after the helper executes.
                # Resolve only this sequence, never retransmit a request.
                if error.code not in ('command_failed', 'timeout'):
                    raise
            return self.receive(30)
        except QAError as error:
            self.failed = True
            detail = (error.details or {}).get('stderr', '').strip().splitlines()
            reason = detail[-1][:320] if detail else error.message
            raise QAError('phone_transport', f'Wired {op} failed. Finish and inspect in a fresh session. {reason}') from error
        except BaseException:
            self.failed = True
            raise

    def close(self):
        try:
            if self.process and self.process.poll() is None:
                try:
                    self.send('phone.stop', {})
                    self.process.wait(timeout=8)
                except (QAError, OSError, subprocess.TimeoutExpired):
                    if self.process.poll() is None:
                        os.killpg(self.process.pid, signal.SIGTERM)
                        try:
                            self.process.wait(timeout=4)
                        except subprocess.TimeoutExpired:
                            os.killpg(self.process.pid, signal.SIGKILL)
                            self.process.wait()
        finally:
            self.file.close()
            self.folder.cleanup()
