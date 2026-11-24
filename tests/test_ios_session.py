import json
import os
from pathlib import Path
import plistlib
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.core import QAError
from app_pilot.ios import Backend
from app_pilot.ios_session import IOSSession


class IOSSessionTests(unittest.TestCase):
    def test_cleanup_refuses_redirected_generations(self):
        session = IOSSession(self.root, 'fixture')
        session.root.mkdir(parents=True)
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'exited.json').touch()
        (session.root / 'runner-12345678').symlink_to(outside, target_is_directory=True)
        for generation in (str(outside), '../../outside', 'runner-12345678'):
            with self.subTest(generation=generation):
                (session.root / 'active.json').write_text(json.dumps({'generation': generation}))
                with self.assertRaisesRegex(QAError, 'runner directory'):
                    session.close()
                self.assertTrue(outside.is_dir())
                self.assertFalse((outside / 'stop').exists())

    def test_post_tap_timeout_returns_unverified_without_replay(self):
        backend = self.make_backend()
        result = backend.native('ui.transition', {'app': 'org.qa.fixture', 'timeout_ms': 100})
        self.assertEqual(result, {'verified': False, 'action': 'tapped', 'reason': 'destination_timeout'})
        self.assertEqual(self.activity.read_text().splitlines().count('ui.transition'), 1)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'helper.xctestrun'
        self.source.write_bytes(plistlib.dumps({'Tests': {'TestBundlePath': '__TESTROOT__/Tests.xctest'}}))
        self.activity = self.root / 'activity'
        executable = self.root / 'xcodebuild'
        executable.write_text('#!' + sys.executable + '\n' + """
import json
import os
from pathlib import Path
import plistlib
import sys
import time

argv = sys.argv
config = plistlib.loads(Path(argv[argv.index('-xctestrun') + 1]).read_bytes())
mailbox = Path(config['Tests']['EnvironmentVariables']['APP_PILOT_SESSION_DIR'])
activity = Path(os.environ['SESSION_TEST_ACTIVITY'])
def record(value):
    with activity.open('a') as stream:
        stream.write(value + '\\n')
record('launch')
(mailbox / 'ready').touch()
previous = None
while not (mailbox / 'stop').exists():
    try:
        envelope = json.loads((mailbox / 'request.json').read_text())
    except FileNotFoundError:
        time.sleep(.01)
        continue
    identifier = envelope['id']
    if identifier == previous:
        time.sleep(.01)
        continue
    previous = identifier
    request = envelope['request']
    record(request['op'])
    if request['op'] == 'ui.transition':
        progress = {'id': identifier, 'phase': 'transition_destination', 'phase_serial': 1}
        staged = mailbox / 'staged-progress.json'
        staged.write_text(json.dumps(progress))
        staged.replace(mailbox / 'progress.json')
        time.sleep(2)
    if request['op'] == 'ui.wait':
        while True:
            time.sleep(1)
    payload = {'id': identifier, 'result': {'value': request['args'].get('text', '')}}
    staged = mailbox / 'staged.json'
    staged.write_text(json.dumps(payload))
    staged.replace(mailbox / 'result.json')
""")
        executable.chmod(0o700)
        env = patch.dict(os.environ, {'PATH': str(self.root) + os.pathsep + os.environ['PATH'],
                                      'SESSION_TEST_ACTIVITY': str(self.activity),
                                      'APP_PILOT_XCTESTRUN': str(self.source)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(lambda: self.make_backend().close_session())

    def make_backend(self):
        backend = Backend('SIM', self.root / 'state')
        backend.session_dir = self.root / 'run'
        return backend

    def test_reuses_runner_across_backends_and_closes_it(self):
        first = self.make_backend()
        self.assertFalse(first.close_session()['closed'])
        self.assertFalse(first.session_ready())
        self.assertFalse(self.activity.exists())
        script = (
            "import sys; from pathlib import Path; from app_pilot.ios import Backend; "
            "root = Path(sys.argv[1]); backend = Backend('SIM', root / 'state'); "
            "backend.session_dir = root / 'run'; "
            "print(backend.native('input.text', {'text': 'café 日本語'})['value'])"
        )
        toolkit = Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'
        host = subprocess.run([sys.executable, '-c', script, str(self.root)], cwd=toolkit,
                              capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(host.stdout.strip(), 'café 日本語')
        second = self.make_backend()
        self.assertTrue(second.session_ready())
        self.assertEqual(second.native('screen.size', {})['value'], '')
        self.assertEqual(self.activity.read_text().splitlines(), ['launch', 'input.text', 'screen.size'])
        self.assertTrue(second.close_session()['closed'])
        self.assertFalse(first.session_ready())
        self.assertFalse(second.close_session()['closed'])
        self.assertEqual(list(self.root.glob('*.xctestrun')), [self.source])

    def test_timeout_quarantines_runner_and_next_command_starts_fresh(self):
        backend = self.make_backend()
        backend.native('screen.size', {})
        with self.assertRaises(QAError) as failure:
            backend.native('ui.wait', {'timeout': .5, 'mode': 'present'})
        self.assertEqual(failure.exception.code, 'inspection_timeout')
        self.assertFalse(backend.session_ready())
        backend.native('screen.size', {})
        self.assertEqual(self.activity.read_text().splitlines(),
                         ['launch', 'screen.size', 'ui.wait', 'launch', 'screen.size'])
