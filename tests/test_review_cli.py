from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.archive.cli import main


class ReviewCLITests(unittest.TestCase):
    def test_args_file_avoids_shell_json_quoting(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'args.json';p.write_text('{"text":"日本語"}')
            backend=Mock();backend.execute.return_value={'typed':True}
            with patch('app_pilot.archive.cli.get_backend',return_value=backend),patch('app_pilot.archive.cli.emit'):
                self.assertEqual(main(['call','input.text','--device','android:emulator-5554','--args-file',str(p)]),0)
            backend.execute.assert_called_once_with('input.text',{'text':'日本語'})

    def test_tree_output_persists_complete_json_and_empty_diagnostics(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'tree.json';backend=Mock();backend.execute.return_value={'elements':[]}
            with patch('app_pilot.archive.cli.get_backend',return_value=backend),patch('app_pilot.archive.cli.emit'):
                status=main(['ui-tree','--device','ios-sim:fixture','--app','org.qa.app','--output',str(p)])
            self.assertEqual(status,0)
            data=json.loads(p.read_text());self.assertEqual(data['result']['tree_status'],'unavailable')
            self.assertIn('diagnostics',data['result'])

    def test_assert_not_visible_does_not_pass_empty_tree(self):
        backend=Mock();backend.execute.return_value={'elements':[]}
        with patch('app_pilot.archive.cli.get_backend',return_value=backend),patch('app_pilot.archive.cli.emit') as emit:
            status=main(['assert-not-visible','--device','ios-sim:fixture','--app','org.qa.app','--text','Notes','--timeout','0.01','--interval','0.005'])
        self.assertEqual(status,2);self.assertEqual(emit.call_args.args[0]['error']['code'],'wait_timeout')

    def test_tap_with_unpaired_coordinates_never_contacts_device(self):
        with patch('app_pilot.archive.cli.get_backend') as backend,patch('app_pilot.archive.cli.emit'):
            status=main(['tap','--device','ios-sim:fixture','--app','org.qa.app','--x','20'])
        self.assertEqual(status,2);backend.assert_not_called()
