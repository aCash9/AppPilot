from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.metadata import app_info
from app_pilot.reporting import generate_report
from app_pilot.core import QAError


class MetadataTests(unittest.TestCase):
    def test_ios_version_does_not_invent_install_timestamp(self):
        backend = Mock(); backend.execute.return_value = {'apps': {'org.qa.app': {'CFBundleShortVersionString': '2.1', 'CFBundleVersion': '17'}}}
        result = app_info(backend, 'ios-sim:fixture', 'org.qa.app')
        self.assertEqual(result['version'], '2.1'); self.assertEqual(result['build'], '17')
        self.assertIsNone(result['installed_at'])

    def test_android_reads_package_manager_timestamps(self):
        backend = Mock(); backend.execute.return_value = {'apps': [{'id': 'org.qa.app'}]}
        backend.shell.return_value = 'versionCode=17 minSdk=26\nversionName=2.1\nfirstInstallTime=2026-11-22 09:00:00\nlastUpdateTime=2026-11-22 10:00:00\n'
        result = app_info(backend, 'android:emulator-5554', 'org.qa.app')
        self.assertEqual(result['build'], '17'); self.assertEqual(result['installed_at'], '2026-11-22 09:00:00')

    def test_missing_app_never_guesses_version(self):
        backend = Mock(); backend.execute.return_value = {'apps': {}}
        with self.assertRaises(QAError): app_info(backend, 'ios-sim:fixture', 'org.qa.app')


class ReportTests(unittest.TestCase):
    def test_command_success_does_not_become_feature_pass(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root/'shot.png').write_bytes(b'evidence')
            steps = root/'steps.json'
            steps.write_text(json.dumps([{'operation': 'ui.tap', 'ok': True, 'evidence': ['shot.png']},
                                         {'name': 'Saved note', 'status': 'passed', 'expected': 'Note persists', 'actual': 'Observed after relaunch'}]))
            output = root/'report.md'
            generate_report(steps, output, 'Notes')
            text = output.read_text()
            self.assertIn('executed', text); self.assertIn('passed', text); self.assertIn('[shot.png](shot.png)', text)
            self.assertIn('![shot.png](shot.png)', text)
            with self.assertRaises(QAError): generate_report(steps, output, 'Notes')

    def test_missing_evidence_is_not_linked_as_existing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d); (p/'steps.json').write_text('[{"name":"Check","evidence":["missing.png"]}]')
            with self.assertRaises(QAError): generate_report(p/'steps.json', p/'report.md', 'Notes')
            self.assertFalse((p/'report.md').exists())

    def test_markdown_cells_escape_application_text(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); (p/'steps.json').write_text('[{"name":"A|B","actual":"one\\ntwo"}]')
            generate_report(p/'steps.json', p/'report.md', 'Notes')
            self.assertIn('A\\|B', (p/'report.md').read_text())
