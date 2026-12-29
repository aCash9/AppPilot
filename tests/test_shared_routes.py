"""A teammate receives just the app checkout, never the first runner's state."""
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.archive import cli
from app_pilot.core import QAError


class Fixture:
    build = '7'
    current = 'home'
    fail = False
    def __init__(self):
        self.actions = []

    def execute(self, op, args):
        if op == 'apps.foreground':
            return {'app': 'org.qa', 'foreground': True}
        if op == 'apps.list':
            return {'apps': ['org.qa']}
        if op == 'ui.tap':
            self.actions.append(args['ref'])
            self.current = 'inbox'
            return {}
        if op == 'ui.screen':
            ids = [self.current, 'button-' + self.current]
            nodes = [dict(identifier=k, ref='ref-' + k, visible=True) for k in ids
                     if args.get('identifier', k) == k]
            return dict(elements=nodes, scope='viewport', inspected_count=2, inspection_complete=True)
        raise AssertionError(op)

    def shell(self, *args):
        return 'versionCode=' + self.build + ' minSdk=26\nversionName=1'

    def transition(self, app, start, target, expected, timeout):
        if start['identifier'] != self.current:
            return dict(verified=False, action='not_attempted', reason='stale')
        self.actions.append(target['identifier'])
        if self.fail:
            raise QAError('timeout', 'Uncertain outcome')
        self.current = expected['identifier']
        return dict(verified=True, action='tapped', reason='expected_visible')


class SharedRoutes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / 'first'
        self.project.mkdir()
        self.run = self.root / 'run'
        (self.run / 'evidence').mkdir(parents=True)
        self.backend = Fixture()
        self.state = patch.dict(os.environ, APP_PILOT_STATE_DIR=str(self.root / 'state'))
        self.state.start()
        self.addCleanup(self.state.stop)
        backend = patch.object(cli, 'get_backend', return_value=self.backend)
        backend.start()
        self.addCleanup(backend.stop)

    def invoke(self, *args, code=0):
        stream = io.StringIO()
        with redirect_stdout(stream):
            actual = cli.main([*map(str, args), '--device', 'android:emulator-5554', '--app', 'org.qa',
                               '--run-dir', str(self.run)])
        self.assertEqual(actual, code, stream.getvalue())
        msg = json.loads(stream.getvalue())
        return msg.get('result', msg.get('error'))

    def learn(self):
        tap = self.invoke('tap', '--learn', 'open-inbox', '--ref', 'ref-button-home', '--start-id', 'home')
        self.assertFalse(tap['memory_saved'])
        self.invoke('confirm-navigation', '--receipt', tap['receipt'], '--expected-id', 'private', code=2)
        self.invoke('confirm-navigation', '--receipt', tap['receipt'], '--expected-id', 'inbox')
        self.invoke('tap', '--learn', 'open-filter', '--start-id', 'inbox',
                    '--target-id', 'button-inbox', '--expected-id', 'filter')
        self.assertEqual(self.backend.actions, ['ref-button-home', 'button-inbox'])
        self.invoke('share-route', '--project', self.project, '--name', 'inbox-filter', '--alias', 'filter inbox',
                    '--via', 'open-inbox', 'open-filter', '--expectation', 'Shows choices', '--source', 'spec.md')
        return self.project / '.app-pilot/android/org.qa'

    def test_fresh_checkout_and_state_resume_stop_and_already_there(self):
        self.learn()
        other = self.root / 'second'
        shutil.copytree(self.project, other)
        self.run = self.root / 'second-run'
        (self.run / 'evidence').mkdir(parents=True)
        with patch.dict(os.environ, APP_PILOT_STATE_DIR=str(self.root / 'second-state')):
            matches = self.invoke('find-route', '--project', other, '--goal', 'filter')
            self.assertEqual(matches['routes'][0]['source'], 'spec.md')
            self.backend.current = 'home'
            self.backend.build = '8'
            args = ('recall-route', '--project', other, '--name', 'inbox-filter')
            self.assertEqual(self.invoke(*args)['completed'], [1, 2])
            self.assertEqual(self.invoke(*args)['reason'], 'already_at_destination')
            self.backend.current = 'inbox'
            self.assertEqual(self.invoke(*args)['completed'], [2])
            self.backend.current = 'dialog'
            self.assertEqual(self.invoke(*args, code=2)['action'], 'not_attempted')
            self.backend.current = 'home'
            self.backend.fail = True
            count = len(self.backend.actions)
            stopped = self.invoke(*args, code=2)
            self.assertEqual(stopped['action'], 'unknown')
            self.assertEqual(stopped['stopped_at'], 1)
            self.assertEqual(len(self.backend.actions), count + 1)

    def test_invalid_later_edge_stops_before_first_tap(self):
        root = self.learn()
        route = json.loads((root / 'routes/inbox-filter.json').read_text())
        path = root / 'edges' / (route['edges'][1] + '.json')
        edge = json.loads(path.read_text())
        edge['target']['identifier'] = 'changed'
        path.write_text(json.dumps(edge))
        self.backend.current = 'home'
        count = len(self.backend.actions)
        self.assertEqual(self.invoke('recall-route', '--project', self.project, '--name', 'inbox-filter',
                                     code=2)['code'], 'invalid_catalog')
        self.assertEqual(len(self.backend.actions), count)

    def test_ios_uses_native_controller_and_uncertain_destination_never_verifies(self):
        from types import SimpleNamespace
        from app_pilot import catalog
        from unittest.mock import Mock
        old = self.learn()
        ios = self.project / '.app-pilot/ios-sim/org.qa'
        shutil.copytree(old, ios)
        opts = SimpleNamespace(name='inbox-filter', timeout_ms=500, project=self.project,
                               device='ios-sim:fixture', app='org.qa')
        backend = Mock()
        backend.execute.side_effect = self.backend.execute
        backend.native.return_value = {'verified': True, 'action': 'tapped'}
        self.backend.current = 'inbox'
        with patch.object(catalog, 'app_info', return_value={'build': '8'}):
            self.assertEqual(catalog.recall(backend, opts, [])['completed'], [2])
            op, args = backend.native.call_args.args
            self.assertEqual((op, args['expected_identifier']), ('ui.transition', 'filter'))
            self.backend.current = 'filter'
            def unavailable(op, args):
                tree = self.backend.execute(op, args)
                if op == 'ui.screen':
                    for node in tree['elements']:
                        node.pop('visible')
                return tree
            backend.execute.side_effect = unavailable
            result = catalog.recall(backend, opts, [])
            self.assertFalse(result['verified'])
            self.assertEqual(result['skipped'], 0)
            self.assertEqual(backend.native.call_count, 1)

    def test_export_conflict_and_incomplete_observation_preserve_state(self):
        root = self.learn()
        path = root / 'routes/inbox-filter.json'
        before = path.read_bytes()
        result = self.invoke('share-route', '--project', self.project, '--name', 'inbox-filter',
                             '--via', 'open-inbox', code=2)
        self.assertEqual(result['code'], 'invalid_catalog')
        self.assertEqual(path.read_bytes(), before)
        original = self.backend.execute
        def partial(op, args):
            tree = original(op, args)
            if op == 'ui.screen':
                tree['truncated'] = True
            return tree
        with patch.object(self.backend, 'execute', side_effect=partial):
            result = self.invoke('recall-route', '--project', self.project, '--name', 'inbox-filter', code=2)
            self.assertEqual(result['code'], 'inspection_incomplete')
        self.assertEqual(len(self.backend.actions), 2)

    def test_ordinary_cli_tap_can_be_learned_without_repeating_it(self):
        self.invoke('ui-screen')
        self.invoke('tap', '--ref', 'ref-button-home')
        observed = self.invoke('ui-screen')['navigation_memory']
        self.assertEqual(observed['status'], 'review_navigation')
        args = ('save-observed-tap', '--receipt', observed['receipt'], '--name', 'open-inbox',
                '--start-identifier', 'home', '--expected-identifier', 'inbox')
        self.invoke(*args, '--target-identifier', 'private', code=2)
        self.invoke(*args, '--target-identifier', 'button-home')
        self.invoke('share-route', '--project', self.project, '--name', 'inbox', '--via', 'open-inbox')
        self.assertEqual(self.backend.actions, ['ref-button-home'])
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(cli.main(['end-run', '--run-dir', str(self.run), '--device', 'android:emulator-5554']), 0)
        self.assertEqual(json.loads(stream.getvalue())['result']['navigation_memory']['shared_routes'], 1)

    def test_intervening_command_invalidates_previous_tap(self):
        self.invoke('ui-screen')
        self.invoke('tap', '--ref', 'ref-button-home')
        self.invoke('list-transitions')
        self.assertNotIn('navigation_memory', self.invoke('ui-screen'))
        self.assertFalse((self.run / 'observed-taps').exists())
