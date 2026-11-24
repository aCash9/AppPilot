import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.core import QAError
from app_pilot.visual_fallback import read_viewport


def png_header(width=320, height=640):
    return b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' + struct.pack('>II', width, height)


class VisualFallbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.run_dir = Path(self.temp.name) / 'run'
        self.backend = Mock()
        self.backend.session_dir = self.run_dir
        self.backend.session_ready.return_value = False

    def test_semantic_timeout_captures_evidence_without_claiming_visibility(self):
        def capture(_op, args):
            destination = Path(args['path'])
            destination.write_bytes(png_header())
            return {'path': str(destination)}
        self.backend.execute.side_effect = capture

        result = read_viewport(
            self.backend, 'ios-sim:SIM', {'app': 'org.example', 'identifier': 'save'},
            lambda: (_ for _ in ()).throw(QAError('inspection_timeout', 'snapshot stalled')),
            timeout=4, semantic_budget=5, query=True)

        self.assertEqual(result['semantic_read']['status'], 'timed_out')
        self.assertAlmostEqual(result['semantic_read']['budget_seconds'], 8 / 3)
        self.assertEqual(result['tree_status'], 'unavailable')
        self.assertIsNone(result['match_count'])
        self.assertIsNone(result['visible'])
        self.assertFalse(result['absence_confirmed'])
        self.assertEqual(result['screenshot']['width'], 320)
        self.assertEqual(result['screenshot']['height'], 640)
        self.assertEqual(Path(result['screenshot']['path']).parent, self.run_dir / 'evidence')
        self.assertIn('App identity', result['next_step'])
        self.backend.execute.assert_called_once()

    def test_successful_semantic_read_does_not_capture(self):
        tree = {'elements': [], 'inspection_complete': False, 'tree_status': 'unavailable'}
        result = read_viewport(self.backend, 'ios-sim:SIM', {}, lambda: tree, timeout=8,
                               semantic_budget=5)
        self.assertEqual(result['semantic_read'], {'status': 'completed'})
        self.assertFalse(result['inspection_complete'])
        self.backend.execute.assert_not_called()

    def test_warm_session_uses_short_readiness_budget(self):
        self.backend.session_ready.return_value = True
        result = read_viewport(self.backend, 'ios-sim:SIM', {}, lambda: {'elements': []},
                               timeout=30, semantic_budget=5)
        self.assertEqual(result['semantic_read'], {'status': 'completed'})
        self.backend.session_ready.assert_called_once_with()

    def test_non_timeout_semantic_failure_is_not_hidden_by_screenshot(self):
        with self.assertRaises(QAError) as error:
            read_viewport(self.backend, 'ios-sim:SIM', {},
                          lambda: (_ for _ in ()).throw(QAError('setup_required', 'helper missing')),
                          timeout=8, semantic_budget=5)
        self.assertEqual(error.exception.code, 'setup_required')
        self.backend.execute.assert_not_called()

    def test_capture_without_valid_png_fails_as_unknown(self):
        def capture(_op, args):
            Path(args['path']).write_bytes(b'not-png')
            return {'path': args['path']}
        self.backend.execute.side_effect = capture
        with self.assertRaises(QAError) as error:
            read_viewport(self.backend, 'ios-sim:SIM', {'app': 'org.example'},
                          lambda: (_ for _ in ()).throw(QAError('timeout', 'semantic deadline')),
                          timeout=6, semantic_budget=2)
        self.assertEqual(error.exception.code, 'visual_fallback_failed')
        self.assertEqual(error.exception.details['semantic_read']['status'], 'timed_out')

    def test_invalid_time_budgets_fail_before_read_or_capture(self):
        for timeout, budget in ((0, 2), (3, 0), (301, 2), (5, float('inf'))):
            with self.subTest(timeout=timeout, budget=budget):
                with self.assertRaises(QAError):
                    read_viewport(self.backend, 'ios-sim:SIM', {}, Mock(), timeout, budget)
        self.backend.execute.assert_not_called()


if __name__ == '__main__':
    unittest.main()
