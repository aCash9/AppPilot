import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.core import QAError, run, write_artifact, validate_request, validate_batch


class CoreTests(unittest.TestCase):
    def test_shell_characters_remain_literal(self):
        text = '日本語 $(echo surprise); `whoami`'
        result = run([sys.executable, '-c', 'import sys;print(sys.argv[1])', text])
        self.assertEqual(result.strip(), text)

    def test_failure_and_timeout_do_not_become_success(self):
        with self.assertRaises(QAError) as failure:
            run([sys.executable, '-c', 'raise SystemExit(7)'])
        self.assertEqual(failure.exception.code, 'command_failed')
        with self.assertRaises(QAError) as timeout:
            run([sys.executable, '-c', 'import time;time.sleep(5)'], timeout=0.05)
        self.assertEqual(timeout.exception.code, 'timeout')

    @unittest.skipUnless(sys.platform != 'win32', 'POSIX process-group ownership')
    def test_timeout_is_bounded_when_child_inherits_output_pipe(self):
        import time
        code = 'import subprocess,sys;subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]);__import__("time").sleep(30)'
        started = time.monotonic()
        with self.assertRaises(QAError) as timeout:
            run([sys.executable, '-c', code], timeout=0.1)
        self.assertEqual(timeout.exception.code, 'timeout')
        self.assertLess(time.monotonic() - started, 3)

    def test_artifacts_never_replace_existing_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'shot.png'
            write_artifact(p, b'first')
            with self.assertRaises(QAError):
                write_artifact(p, b'second')
            self.assertEqual(p.read_bytes(), b'first')

    def test_all_batch_inputs_validated_before_execution(self):
        steps = [{'operation': 'apps.launch', 'args': {'app': 'com.example.qa'}},
                 {'operation': 'ui.tap', 'args': {'x': 5}}]
        with self.assertRaises(QAError):
            validate_batch(steps)

    def test_numeric_inputs_are_finite_and_paired(self):
        for args in ({'latitude': 1}, {'latitude': float('nan'), 'longitude': 1}, {'latitude': 91, 'longitude': 1}):
            with self.assertRaises(QAError):
                validate_request('location.set', args)
        with self.assertRaises(QAError):
            validate_request('ui.tap', {'x': True, 'y': 1})

    def test_unknown_operations_are_explicit(self):
        with self.assertRaises(QAError) as error:
            validate_request('made.up', {})
        self.assertEqual(error.exception.code, 'unknown_operation')


class InspectionPhaseTests(unittest.TestCase):
    def test_stuck_snapshot_is_killed_before_global_timeout(self):
        import time
        code = 'import time;print("APP_PILOT_PHASE:snapshot",flush=True);time.sleep(10)'
        started=time.monotonic()
        with self.assertRaises(QAError) as failure:
            run([sys.executable,'-c',code],timeout=5,phase_timeouts={'startup':2,'snapshot':0.1})
        self.assertEqual(failure.exception.code,'timeout')
        self.assertEqual(failure.exception.details['phase'],'snapshot')
        self.assertLess(time.monotonic()-started,2)

    def test_phase_changes_do_not_discard_final_output(self):
        code='import time;print("APP_PILOT_PHASE:snapshot",flush=True);time.sleep(.05);print("APP_PILOT_PHASE:traversal",flush=True);time.sleep(.05);print("done",flush=True)'
        output=run([sys.executable,'-c',code],timeout=3,phase_timeouts={'startup':2,'snapshot':1,'traversal':1})
        self.assertTrue(output.endswith('done\n'))

    def test_outer_observation_deadline_caps_phase_watchdog(self):
        from app_pilot.core import process_deadline
        import time
        started=time.monotonic()
        with process_deadline(.1), self.assertRaises(QAError):
            run([sys.executable,'-c','import time;time.sleep(10)'],timeout=5,phase_timeouts={'startup':3})
        self.assertLess(time.monotonic()-started,1)

    def test_partial_progress_line_does_not_hide_snapshot_phase(self):
        code='import sys,time;sys.stdout.write("APP_PILOT_PHASE:snap");sys.stdout.flush();time.sleep(.15);print("shot",flush=True);time.sleep(10)'
        with self.assertRaises(QAError) as failure:
            run([sys.executable,'-c',code],timeout=2,phase_timeouts={'startup':.6,'snapshot':.1})
        self.assertEqual(failure.exception.details['phase'],'snapshot')

if __name__ == '__main__':
    unittest.main()
