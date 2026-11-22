from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.ios import Backend
from app_pilot.core import QAError


class ScopedDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.backend = Backend('selected-sim', Path(self.temp.name))

    @patch('app_pilot.metadata.app_info', return_value={'executable': 'Spendly'})
    @patch('app_pilot.ios.run', return_value='[]')
    def test_empty_app_logs_report_exact_executable_scope(self, run, info):
        result = self.backend.execute('logs.get', {'app': 'org.qa.app', 'seconds': 30})
        args = run.call_args.args[0]
        self.assertEqual(args[args.index('--predicate') + 1], 'process == "Spendly"')
        self.assertEqual(result['records'], [])
        self.assertIn('No app logs', result['message'])

    @patch.object(Backend, 'scoped_crashes')
    def test_bundle_filter_does_not_match_similar_app_name(self, reports):
        reports.return_value = [(Path('/tmp/other.ips'), json.dumps({'bundleID': 'org.qa.app.other'})),
                                (Path('/tmp/ours.ips'), json.dumps({'bundleID': 'org.qa.app'}))]
        result = self.backend.execute('crashes.list', {'app': 'org.qa.app'})
        self.assertEqual([r['name'] for r in result['crashes']], ['ours.ips'])

    @patch.object(Backend, 'scoped_crashes', return_value=[])
    def test_no_matching_crash_is_not_proof_no_crash_exists(self, reports):
        result = self.backend.execute('crashes.list', {'app': 'org.qa.app'})
        self.assertIn('No matching app crash', result['message'])
        self.assertIn('absence is not proof', result['scope'])

    @patch('app_pilot.ios.run')
    def test_unsupported_log_filters_are_not_ignored(self, run):
        with self.assertRaises(QAError): self.backend.execute('logs.get', {'filters': ['nonsense']})
        run.assert_not_called()
