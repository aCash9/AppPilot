"""Synthetic images and native transports, no device required."""
import json
import re
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills/app-pilot/toolkit'))
from app_pilot.visual import Session
from app_pilot.pixels import Frame
from app_pilot.core import QAError


def png(scene=1, button=2, mode=0, boundary=40):
    def chunk(tag, payload):
        return struct.pack('>I', len(payload)) + tag + payload + struct.pack('>I', zlib.crc32(tag+payload))
    lines = []
    for y in range(160):
        value = scene if y < boundary else button
        row = bytes([value]*240)
        if mode == 1:
            row = row[:3]+bytes(237)
        elif mode == 2 and y:
            row = bytes([(value-(scene if y <= boundary else button)) % 256]*240)
        elif mode in (3, 4):
            above = 0 if not y else scene if y <= boundary else button
            if mode == 3:
                first, rest = above//2, (above+value)//2
            else:
                first, rest = above, value
            row = bytes([(value-first)%256]*3 + [(value-rest)%256]*237)
        lines.append(bytes([mode])+row)
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR', struct.pack('>IIBBBBB', 80, 160, 8, 2, 0, 0, 0))+
            chunk(b'IDAT', zlib.compress(b''.join(lines)))+chunk(b'IEND', b''))


class Device:
    def __init__(self):
        self.image = png()
        self.actions = []
        self.active = True
        self.crash = False

    def execute(self, op, args):
        if op == 'apps.foreground':
            return dict(app='org.qa' if self.active else 'other', foreground=self.active)
        if op == 'screen.size':
            return dict(width=80, height=160, scale=2, pixel_width=80, pixel_height=160)
        if op == 'screen.screenshot':
            Path(args['path']).write_bytes(self.image)
            return {}
        assert op in ('ui.tap', 'ui.swipe', 'input.text', 'ui.long_press')
        self.actions.append((op, args))
        if self.crash:
            raise QAError('timeout', 'Unknown outcome')
        self.image = png(3 if len(self.actions) == 1 else 4)
        return {}

    def close_session(self):
        pass


class VisualTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.build = dict(build='7', version='1')
        for mock in [patch('app_pilot.paths.workspace_root', return_value=self.root),
                     patch('app_pilot.visual.state_root', return_value=self.root/'state'),
                     patch('app_pilot.visual.app_info', return_value=self.build),
                     patch('app_pilot.visual.time.sleep')]:
            mock.start()
            self.addCleanup(mock.stop)
        self.start()

    def start(self, target='ios-sim:test'):
        self.device = Device()
        self.s = Session(self.device, target, 'org.qa', 'Search')
        self.s.open()
        self.addCleanup(self.s.lock.close)
        self.do = self.s.handle

    def learn(self):
        self.do(['mark', 'home', [0,0,20,20], {'milo':[40,100]}])
        self.assertEqual(self.do(['go','home.milo','chat'])['pending'], 'chat')
        self.do(['mark','chat',[0,0,20,20],{'next':[30,120,30,60]}])

    def test_unavailable_viewer_never_blocks_learning_startup_or_replay(self):
        maps = self.root/'state'/'maps'
        maps.write_text('blocked')
        with patch.dict(sys.modules, {'app_pilot.app_map': None}):
            self.learn()
            self.assertNotIn('app_map', self.s.finish())
            self.start()
            self.assertNotIn('app_map', self.do(['graph']))
            self.assertEqual(self.do(['reach','chat'])['screen'],'chat')
            self.assertNotIn('app_map', self.s.finish())
        self.assertEqual(maps.read_text(),'blocked')

    def test_app_map_is_derived_and_cross_device_hints_never_execute(self):
        self.learn()
        from app_pilot.app_map import export_map
        state = self.root/'state'
        self.assertFalse((state/'maps').exists())
        graph = export_map(state, 'org.qa')
        self.assertIn('milo', graph.read_text())
        snapshot = graph.read_bytes()
        before = self.s.path.read_bytes()
        self.s.finish()
        self.start('android:emulator-5554')
        self.assertEqual(self.do(['graph', 'home'])['hints'], [('home','milo','chat')])
        self.assertFalse(self.do(['map']))
        self.assertFalse(self.do(['paths']))
        with self.assertRaises(ValueError):
            self.do(['reach','chat'])
        self.assertFalse(self.device.actions)
        self.do(['tap',25,100])
        self.assertEqual(snapshot, graph.read_bytes())
        export_map(state, 'org.qa')
        self.assertIn('android', graph.read_text())
        for private in ('ios-sim:test', 'coords', 'patch', 'digest', 'emulator-5554'):
            self.assertNotIn(private, graph.read_text())
        self.s.finish()
        self.start()
        self.assertEqual(before, self.s.path.read_bytes())
        self.assertEqual(self.do(['paths'])['chat'], ['home.milo'])

    def test_app_map_does_not_import_unrelated_app_or_promote_observations(self):
        self.learn()
        self.s.finish()
        self.device = Device()
        self.device.execute_old = self.device.execute
        self.device.execute = lambda op,args: (dict(app='org.other', foreground=True)
            if op == 'apps.foreground' else self.device.execute_old(op,args))
        other = Session(self.device, 'ios-sim:test','org.other','Check')
        self.addCleanup(lambda: other.lock.close())
        self.assertEqual(other.open()['hints'],[])
        other.handle(['tap', 25, 100])
        from app_pilot.app_map import projection, export_map
        layout = projection(other.memory)
        self.assertEqual(layout['observations'],1)
        self.assertEqual(layout['edges'],[])
        self.assertNotIn('milo',export_map(self.root/'state', 'org.other').read_text())

    def test_stale_edge_repair_requires_same_verified_destination(self):
        self.learn()
        self.s.finish()
        self.start()
        self.device.image = png(1, 7)
        with self.assertRaisesRegex(ValueError,'control changed'):
            self.do(['go','home.milo'])
        self.assertFalse(self.do(['paths']))
        self.assertFalse(self.device.actions)
        self.do(['tap', 32, 110])
        with self.assertRaises(ValueError):
            self.do(['repair','milo','unknown'])
        self.do(['repair','milo','chat'])
        self.assertEqual(self.s.memory['retired'][0]['binding']['coords'],[40,100])
        self.assertEqual(self.s.screens['home']['controls']['milo']['coords'],[32,110])
        from app_pilot.app_map import projection
        edge = projection(self.s.memory)['edges'][0]
        self.assertEqual(edge['status'],'verified')
        self.assertEqual([h['status'] for h in edge['history']],['verified','stale','verified'])
        self.assertEqual(len(self.device.actions),1)

    def test_blocked_edge_excluded_until_proven_arrival(self):
        self.learn()
        self.s.finish()
        self.start()
        self.device.crash = True
        with self.assertRaises(QAError):
            self.do(['go','home.milo'])
        self.do(['see'])
        self.assertFalse(self.do(['paths']))
        with self.assertRaisesRegex(ValueError, 'Blocked route'):
            self.do(['navigate','home.milo'])
        with self.assertRaisesRegex(ValueError, 'Destination not verified'):
            self.do(['verify-arrival','home.milo'])
        self.device.image = png(3)
        self.do(['verify-arrival','home.milo'])
        item = self.s.screens['home']['controls']['milo']
        self.assertEqual(item['status'],'verified')
        self.assertEqual(item['failures'],1)
        self.assertEqual(len(self.device.actions),1)

    def test_toolbar_move_rebinds_only_via_fresh_guard_and_known_destination(self):
        self.learn()
        self.s.finish()
        self.start()
        self.device.image = png(3, 2, boundary=20)
        self.do(['see'])
        original = self.device.execute
        def close(op,args):
            result = original(op,args)
            if op == 'ui.tap':
                self.device.image = png()
                button = dict(name='close',box=[args['x']-2,11,4,4],button=True,selected=False)
                result['navigation'] = dict(before=[button],after=[dict(button,name='home',button=False)])
            return result
        self.device.execute = close
        self.do(['tap',10,26])
        self.assertEqual(self.do(['map'])['chat']['close'],'home')
        self.device.image = png(3, 7, boundary=20)
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.do(['go','chat.close'])
        self.do(['tap',60,26])
        self.assertEqual(self.s.screens['chat']['controls']['close']['coords'],[60,26])
        self.assertEqual(self.s.memory['retired'][0]['binding']['coords'],[10,26])

    def test_planner_avoids_conditional_failed_and_stale_shortcuts(self):
        from app_pilot.navigation import paths
        choices = {'account_restored_debug':dict(to='debug'), 'account':dict(to='account')}
        screens = dict(home=dict(controls=choices),account=dict(controls=dict(debug=dict(to='debug'))),
                       debug=dict(controls={}))
        self.assertEqual(paths(screens,'home')['debug'],['home.account','account.debug'])
        choices['account']['status']='stale'
        self.assertEqual(paths(screens,'home')['debug'],['home.account_restored_debug'])
        choices['shortcut']=dict(to='debug',failures=5)
        del choices['account']['status']
        self.assertEqual(paths(screens,'home')['debug'],['home.account','account.debug'])
        choices['shortcut']['successes']=100
        self.assertEqual(paths(screens,'home')['debug'],['home.shortcut'])

    def test_new_toolbar_learning_needs_native_and_visual_proof(self):
        from app_pilot.navigation import infer_navigation
        button = dict(name='close',box=[1,2,8,8],button=True,selected=False)
        info = dict(before=[button],after=[dict(button,name='home',button=False)])
        def infer(dest):
            return infer_navigation(info,(80,160),2,[8,12],'chat',dest)
        self.assertEqual(infer('home'),('close','home',None,None,None,[2,4,16,16]))
        self.assertIsNone(infer(None))
        info['after'].append(button)
        self.assertIsNone(infer('home'))

    def test_replay_across_runs_and_report(self):
        self.learn()
        self.assertEqual(self.device.actions[0][1]['x'], 20)
        self.do(['go','chat.next','details'])
        self.do(['mark','details',[0,0,20,20],{}])
        self.s.finish()
        self.start()
        self.assertEqual(self.do(['run','home.milo','chat.next'])['screen'], 'details')
        self.assertEqual(self.device.actions[-1][1]['y2'], 30)
        self.do(['check','passed','Details open','Title visible'])
        report = Path(self.s.finish()['report']).read_text()
        self.assertIn('Title visible', report)
        links = re.findall(r'\]\(([^)]+\.png)\)', report)
        self.assertTrue(links)
        for link in links:
            self.assertTrue((self.s.run/link).is_file(),link)
        self.assertFalse(list((self.root/'state').rglob('*.png')))

    def test_visit_delayed_checks_resolve_specific_evidence(self):
        self.learn()
        self.do(['go','chat.next','details'])
        self.do(['mark','details',[0,0,20,20],{}])
        self.s.finish()
        self.start()
        with self.assertRaises(ValueError):
            self.do(['visit','chat','unknown'])
        self.assertFalse(self.device.actions)
        result = self.do(['visit','chat','details'])
        first, last = result['checkpoints']
        self.assertEqual(result['screen'],'details')
        self.assertEqual(last['evidence_id'],result['evidence_id'])
        self.do(['check','passed','Chat message field','Visible earlier',first['evidence_id']])
        self.do(['check','passed','Details page','Title visible',last['evidence_id']])
        with self.assertRaises(ValueError):
            self.do(['check','passed','Invalid','Wrong run','../anything'])
        report = Path(self.s.finish()['report']).read_text()
        chat = next(line for line in report.splitlines() if 'Chat message field' in line)
        self.assertIn(first['evidence_id'],chat)
        self.assertNotIn(last['evidence_id'],chat)

    def test_hundred_steps_stop_at_70_then_resume_without_replaying(self):
        self.learn()
        self.s.screens['chat']['controls']['next']['to'] = 'home'
        device = self.device
        device.image = png()
        device.actions.clear()
        original = device.execute
        def alternating(op,args):
            reply = original(op,args)
            if op in ('ui.tap','ui.swipe'):
                count = len(device.actions)
                device.image = png(3 if count%2 else 1, 8 if count == 69 else 2)
            return reply
        device.execute = alternating
        self.do(['see'])
        with self.assertRaisesRegex(ValueError,'control changed'):
            self.do(['navigate']+['home.milo','chat.next']*50)
        progress = self.s.flow_progress
        self.assertEqual((progress['completed'],progress['number'],progress['total']),(69,70,100))
        self.assertFalse(progress['dispatched'])
        self.assertEqual(len(device.actions),69)
        token = progress['journey']
        self.assertEqual(self.do(['journey',token])['last_verified']['number'],69)
        # Remove the simulated obstruction. Only step 70 and onward may execute.
        device.image = png(3)
        result = self.do(['resume',token])
        self.assertEqual(len(device.actions),100)
        self.assertEqual(result['flow']['completed'],100)
        self.assertEqual(len(result['checkpoints']),100)
        with self.assertRaisesRegex(ValueError,'already complete'):
            self.do(['resume',token])
        self.assertEqual(len(device.actions),100)

    def test_lost_ack_recovery_in_fresh_session_never_resends(self):
        self.learn()
        self.do(['go','chat.next','details'])
        self.do(['mark','details',[0,0,20,20],{}])
        self.s.finish()
        self.start()
        self.device.crash = True
        with self.assertRaises(QAError):
            self.do(['navigate','home.milo','chat.next'])
        token = self.s.flow_progress['journey']
        self.assertTrue(self.s.flow_progress['dispatched'])
        self.s.finish()
        self.start()
        with self.assertRaisesRegex(ValueError,'Never repeat'):
            self.do(['resume',token])
        self.assertFalse(self.device.actions)
        self.device.image = png(3)
        original = self.device.execute
        def recovered(op,args):
            result = original(op,args)
            if op == 'ui.swipe':
                self.device.image = png(4)
            return result
        self.device.execute = recovered
        result = self.do(['resume',token])
        self.assertEqual([op for op,_ in self.device.actions],['ui.swipe'])
        self.assertTrue(result['checkpoints'][0]['recovered'])
        self.assertEqual(result['screen'],'details')

    def test_changed_control_and_wrong_screen_stop_before_tap(self):
        self.learn()
        for image in (png(1,5), png(3)):
            self.device.image = image
            with self.assertRaises(ValueError):
                self.do(['run','home.milo'])
        self.assertEqual(len(self.device.actions), 1)

    def test_no_replay_of_uncertain_action(self):
        self.do(['mark','home',[0,0,20,20],{'milo':[40,100]}])
        self.device.crash = True
        with self.assertRaises(QAError):
            self.do(['go','home.milo','chat'])
        with self.assertRaises(ValueError):
            self.do(['tap',40,100])
        self.assertEqual(len(self.device.actions), 1)
        self.assertIsNone(self.do(['map'])['home']['milo'])
        self.assertIn('Outcome unknown', (self.s.run/'steps.json').read_text())

    def test_android_coordinates_and_text_privacy(self):
        self.s.finish()
        self.start('android:emulator-5554')
        self.do(['swipe',40,130,40,50])
        self.assertEqual(self.device.actions[-1][1]['y1'],130)
        self.do(['skip'])
        self.do(['type','example-private-input'])
        self.assertNotIn('example-private-input', (self.s.run/'steps.json').read_text())
        self.assertEqual(self.do(['map']), {})

    def test_build_reuse_and_foreground(self):
        self.learn()
        self.s.finish()
        self.build['build'] = '8'
        self.start()
        self.assertEqual(self.do(['map'])['home']['milo'], 'chat')
        self.device.active = False
        with self.assertRaises(ValueError):
            self.do(['tap',1,1])
        self.assertFalse(self.device.actions)

    def test_guided_raw_navigation_then_independent_recall(self):
        anchor = [0,0,20,20]
        first = self.do(['tap',40,100])
        self.assertIsNone(first['candidate']['source'])
        self.do(['confirm','account','account',anchor,'shop',anchor])
        self.do(['tap',30,90])
        self.do(['confirm','debug','debug',anchor])
        self.assertEqual(self.s.finish()['learning']['learned'],2)
        self.build.update(build=None,version='new')
        session = Session(Device(), 'ios-sim:test', 'org.qa', 'Recall')
        self.addCleanup(lambda: session.lock.close())
        info = session.open()
        route = next(k for k,v in info['journeys'].items() if len(v)==2)
        self.assertEqual(session.handle(['play',route])['screen'],'debug')
        self.assertEqual(session.finish()['learning']['replayed'],2)

    def test_passive_observation_survives_without_manual_commands(self):
        self.do(['tap',40,100])
        self.do(['swipe',40,130,40,50])
        self.do(['type','never-stored'])
        self.assertEqual(self.s.finish()['learning']['observed'],2)
        self.start()
        self.assertEqual(len(self.do(['observations'])),2)
        self.assertFalse(self.do(['routes']))
        self.assertFalse(self.do(['paths']))
        self.assertNotIn('never-stored',self.s.path.read_text())
        self.assertNotIn('coords',self.s.path.read_text())

    def test_native_taps_learn_and_compose_without_agent_bookkeeping(self):
        def item(name,box,button=False,selected=False):
            return dict(name=name,box=box,button=button,selected=selected)
        def tabs(active):
            return [item(label,[x,68,12,9],True,label==active)
                    for x,label in [(1,'home'),(26,'account')]]
        home = [item('home',[1,2,20,8])] + tabs('home')
        account = [item('account',[2,2,22,8]),item('debug',[1,40,10,12])] + tabs('account')
        debug = [item('debug settings',[4,2,30,8]),item('environments',[1,20,28,8])]
        original = self.device.execute
        def native(op,args):
            result = original(op,args)
            if op == 'ui.tap':
                old,new = [(home,account),(account,debug)][len(self.device.actions)-1]
                result['navigation'] = dict(before=old,after=new)
            return result
        self.device.execute = native
        self.assertEqual(self.do(['tap',60,140])['screen'],'account')
        self.assertEqual(self.do(['tap',40,90])['screen'],'debug_settings')
        self.assertEqual(self.s.screens['account']['controls']['debug']['guard']['box'],[2,80,20,24])
        self.assertEqual(self.s.finish()['learning']['automatic'],2)
        self.start()
        path = self.do(['paths'])['debug_settings']
        self.assertEqual(path,['home.account','account.debug'])
        self.assertEqual(self.do(['navigate',*path])['screen'],'debug_settings')
        self.assertEqual(self.s.counts['replayed'],2)
        self.s.finish()
        self.start()
        self.do(['navigate','home.account'])
        self.s.screens['account']['controls']['debug']['guard']['digest'] = 'stale'
        with self.assertRaisesRegex(ValueError,'Row label'):
            self.do(['reach','debug_settings'])
        self.assertEqual(len(self.device.actions),1)

    def test_reach_uses_only_verified_navigation(self):
        self.learn()
        self.s.finish()
        self.start()
        with self.assertRaises(ValueError):
            self.do(['reach','missing'])
        self.assertFalse(self.device.actions)
        self.assertEqual(self.do(['reach','chat'])['inputs'],1)
        self.assertEqual(self.do(['reach','chat'])['inputs'],0)
        self.assertEqual(len(self.device.actions),1)

    def test_restored_tab_is_distinct_and_needs_destination_evidence(self):
        from app_pilot.navigation import infer_navigation
        def bar(active):
            return [dict(name=n,box=[x,68,12,9],button=True,selected=active==n)
                    for n,x in [('shop',1),('account',26)]]
        info = dict(before=bar('shop'),after=bar('account')+[
            dict(name='debug settings',box=[3,3,24,8],button=False,selected=False)])
        def infer():
            return infer_navigation(info,(80,160),2,[60,140],'home',None)
        self.assertIsNone(infer())
        info['after'].append(dict(name='environments',box=[0,20,20,8],button=False,selected=False))
        self.assertEqual(infer()[:2],('account_restored_debug','debug_settings'))

    def test_ambiguous_hit_never_auto_learns(self):
        from app_pilot.navigation import infer_navigation
        button = dict(name='account',box=[26,68,12,9],button=True,selected=True)
        info = dict(before=[button,button],after=[button])
        self.assertIsNone(infer_navigation(info,(80,160),2,[60,140],'home','account'))

    def test_unresolved_learning_visible(self):
        self.do(['tap',40,100])
        summary = self.s.finish()['learning']
        self.assertEqual(summary['observed'],1)
        self.assertEqual(summary['learned'],0)
        self.assertIn('Observation only',(self.s.run/'report.md').read_text())

    def test_legacy_map_and_zoom(self):
        self.learn()
        self.s.finish()
        old = self.s.memory
        old['scope'] = dict(device='ios-sim:test',app='org.qa',size=[80,160],scale=2,build='7',version='1')
        self.s.path.rename(self.s.path.with_name('old.json'))
        self.s.path.with_name('old.json').write_text(json.dumps(old))
        self.build.update(build='8',version='2')
        self.start()
        self.assertIn('home',self.do(['map']))
        self.assertEqual(set(self.s.memory['scope']),{'device','app','zoom'})
        self.s.finish()
        zoomed = Session(Device(),'ios-sim:test','org.qa','Zoom','extreme')
        self.addCleanup(lambda: zoomed.lock.close())
        self.assertFalse(zoomed.open()['screens'])
        zoomed.finish()
        original = Device.execute
        def changed(device, op, args):
            result = original(device, op, args)
            if op == 'screen.size':
                result['scale'] = 3
            return result
        with patch.object(Device,'execute',changed):
            self.start()
            self.assertFalse(self.do(['map']))

    def test_android_zoom_uses_effective_density(self):
        self.s.finish()
        with patch.object(Device, 'shell', create=True) as shell:
            shell.return_value = 'Physical density: 320'
            self.start('android:test')
            self.learn()
            self.s.finish()
            shell.return_value = 'Physical density: 320\nOverride density: 400'
            self.start('android:test')
            self.assertEqual(self.s.memory['scope']['zoom']['viewport'], [32,64])
            self.assertFalse(self.do(['map']))
            self.s.finish()
            shell.return_value = 'Physical density: 320'
            self.start('android:test')
            self.assertIn('home', self.do(['map']))

    def test_png_filters_and_bounds(self):
        path = self.root/'test.png'
        digests = []
        for mode in range(5):
            path.write_bytes(png(mode=mode))
            digests.append(Frame(path).region([4,5,20,100]))
        self.assertEqual(len(set(digests)),1)
        with self.assertRaises(ValueError):
            Frame(path).region([-1,2,5,4])
        with self.assertRaises(ValueError):
            self.do(['tap',80,20])

    def test_disconnected_sequence_rejected_before_first_input(self):
        self.learn()
        self.s.finish()
        self.start()
        with self.assertRaises(ValueError):
            self.do(['run','home.milo','home.milo'])
        self.assertFalse(self.device.actions)

    def test_discovery_and_recall_route_without_dedicated_save(self):
        self.do(['mark','home',[0,0,20,20],{}])
        self.do(['mark','home',None,{'milo':[40,100]}])
        self.do(['go','home.milo'])
        self.assertFalse(self.do(['routes']))
        self.do(['mark','chat',[0,0,20,20],{}])
        route, = self.do(['routes','milo'])
        self.s.finish()
        self.start()
        self.assertEqual(self.do(['play',route])['screen'], 'chat')
        self.assertEqual(self.s.counts['replayed'], 1)

    def test_unstable_destination_not_learned(self):
        self.do(['mark','home',[0,0,20,20],{'milo':[40,100]}])
        self.do(['go','home.milo','chat'])
        self.device.image = png(9)
        with self.assertRaises(ValueError):
            self.do(['mark','chat',[0,0,20,20],{}])
        self.assertEqual(self.do(['map']), {'home': {'milo':None}})
        self.assertFalse(self.do(['routes']))

    def test_session_transport_replay_and_stop_on_error(self):
        import importlib.util
        import io
        script = Path(__file__).resolve().parents[1]/'skills/app-pilot/scripts/pilot.py'
        spec = importlib.util.spec_from_file_location('pilot',script)
        pilot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pilot)
        self.learn()
        self.s.finish()
        target = 'ios-sim:test'
        device = Device()
        commands = [['devices','ios'],['start',target,'org.qa','Milo'],['run','home.milo'],
                    ['run','home.milo'],['tap',40,100]]
        stdin = io.StringIO(''.join(json.dumps(cmd)+'\n' for cmd in commands))
        stdout = io.StringIO()
        with patch.object(pilot,'discover',return_value={'devices':[{'id':target}],'errors':[]}), \
                patch.object(pilot,'get_backend',return_value=device), \
                patch('sys.stdin',stdin), patch('sys.stdout',stdout):
            self.assertEqual(pilot.main(),1)
        replies = [json.loads(s) for s in stdout.getvalue().splitlines()]
        self.assertEqual(replies[2]['result']['screen'],'chat')
        self.assertFalse(replies[3]['ok'])
        self.assertTrue(Path(replies[-1]['report']).is_file())
        self.assertEqual(len(device.actions),1)

    def test_unknown_wait_does_not_claim_success_or_drop_pending(self):
        self.do(['mark','home',[0,0,20,20],{'milo':[40,100]}])
        self.do(['go','home.milo','chat'])
        result = self.do(['wait','chat'])
        self.assertTrue(result['settled'])
        self.assertFalse(result['verified'])
        self.assertEqual(result['pending'],'chat')
        self.assertFalse(self.do(['routes']))
        self.do(['mark','chat',[0,0,20,20],{}])
        self.assertEqual(self.do(['map'])['home']['milo'],'chat')
        self.assertEqual(len(self.device.actions),1)

    def test_busy_owner_and_partial_report(self):
        other = Session(Device(),self.s.device,'org.qa','Other')
        with self.assertRaises(QAError) as error:
            other.open()
        self.assertEqual(error.exception.code,'device_busy')
        self.assertIn(self.s.run.name,str(error.exception))
        self.assertIn('partial',(self.s.run/'report.md').read_text())
        self.assertTrue((self.s.run/'developer-metrics.md').exists())
        self.s.finish()
        self.start()

    def test_raw_candidate_requires_explicit_classification(self):
        self.do(['mark','home',[0,0,20,20],{}])
        self.assertIn('candidate',self.do(['tap',40,100]))
        self.assertFalse(self.do(['routes']))
        self.do(['confirm','milo','chat',[0,0,20,20]])
        self.assertEqual(self.do(['map'])['home']['milo'],'chat')
        self.assertEqual(len(self.device.actions),1)
        self.assertNotIn('candidate', self.do(['type','QA sample']))

    def test_changed_mapping_returns_new_frame(self):
        self.device.image = png(7)
        with self.assertRaises(ValueError):
            self.do(['mark','home',[0,0,20,20],{}])
        self.assertTrue(self.s.ready)
        self.do(['mark','home',[0,0,20,20],{}])
        self.assertEqual(self.s.identify(),'home')

    def test_mapped_raw_tap_uses_live_navigation_checks(self):
        self.do(['mark','home',[0,0,20,20],{'milo':[40,100]}])
        self.do(['tap',40,100])
        self.do(['mark','chat',[0,0,20,20],{}])
        self.assertEqual(self.do(['map'])['home']['milo'],'chat')
        self.assertEqual(len(self.device.actions),1)

    def test_real_idle_signal_finalizes_and_releases_lock(self):
        import subprocess
        import signal
        import select
        script = Path(__file__).resolve().parents[1]/'skills/app-pilot/scripts/pilot.py'
        code = """
import sys,runpy
from pathlib import Path
from unittest.mock import patch
from test_visual import Device
pilot = runpy.run_path(sys.argv[1])
root = Path(sys.argv[2])
target = 'android:emulator-5554'
pilot['main'].__globals__.update(discover=lambda p:dict(devices=[dict(id=target)],errors=[]),
                                get_backend=lambda d:Device())
with patch('app_pilot.paths.workspace_root', return_value=root), patch('app_pilot.visual.state_root',return_value=root/'state'), patch('app_pilot.visual.app_info',return_value=dict(build='7',version='1')):
    sys.exit(pilot['main']())
"""
        with subprocess.Popen([sys.executable,'-B','-c',code,str(script),str(self.root)],
                              cwd=Path(__file__).parent, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as child:
            try:
                for command in (['devices','android'],['start','android:emulator-5554','org.qa','Idle']):
                    print(json.dumps(command),file=child.stdin,flush=True)
                    self.assertTrue(select.select([child.stdout],[],[],5)[0])
                    reply=json.loads(child.stdout.readline())
                    self.assertTrue(reply['ok'])
                child.send_signal(signal.SIGALRM)
                self.assertEqual(child.wait(timeout=5),1)
                report = Path(reply['result']['run'])/'report.md'
                self.assertIn('Idle timeout',report.read_text())
            finally:
                if child.poll() is None:
                    child.kill()
        self.s.finish()
        self.start('android:emulator-5554')

    def test_known_go_polls_loading_frame_without_a_second_tap(self):
        self.learn()
        self.s.finish()
        self.start()
        execute = self.device.execute
        frames = iter([png(1), png(9), png(3)])
        def loading(op, args):
            if op == 'screen.screenshot':
                self.device.image = next(frames)
            return execute(op, args)
        self.device.execute = loading
        self.assertEqual(self.do(['go','home.milo'])['screen'],'chat')
        self.assertEqual(len(self.device.actions),1)

    def setup_debug_device(self, selected=2, apply=True):
        # 1 home, 2 account, 3 scrolled account, 4 debug, 5 chat.
        device = self.device
        execute = device.execute
        def step(op, args):
            nonlocal selected
            result = execute(op, args)
            if op == 'ui.swipe':
                device.image = png(3)
            if op == 'ui.tap':
                x = args['x']
                if x == 5:
                    device.image = png(2)
                elif x == 10:
                    device.image = png(4,selected,boundary=60)
                elif x == 15:
                    if apply:
                        selected = 8
                    device.image = png(4,selected,boundary=60)
                elif x == 20:
                    device.image = png(1)
                elif x == 25:
                    device.image = png(5)
            return result
        device.execute = step

    def train_stage(self):
        self.setup_debug_device()
        anchor = [0,0,20,20]
        self.do(['mark','home',anchor,{'account':[10,15],'milo':[50,15]}])
        self.do(['go','home.account','account'])
        self.do(['mark','account',anchor,{'scroll':[20,120,20,40]}])
        self.do(['go','account.scroll','lower'])
        self.do(['mark','lower',anchor,{'debug':[20,15]}])
        self.do(['go','lower.debug','debug'])
        self.do(['mark','debug',anchor,{'back':[40,15]}])
        self.do(['save-flow','open_debug'])
        self.do(['tap',30,100])
        self.do(['remember-setting','stage',[0,80,60,30]])
        self.do(['go','debug.back','home'])
        self.do(['save-flow','stage','open_debug','@stage','debug.back'])
        self.do(['go','home.milo','chat'])
        self.do(['mark','chat',anchor,{}])
        self.s.finish()
        self.start()

    def test_setup_composes_with_feature_in_fresh_session(self):
        self.train_stage()
        self.setup_debug_device()
        self.assertIn('open_debug',self.do(['flows','open debug']))
        self.assertEqual(self.do(['flows','stage'])['stage']['end'],'home')
        reply = self.do(['ensure','stage','home.milo'])
        self.assertEqual(reply['screen'],'chat')
        self.assertEqual(reply['flow']['setting'],'changed')
        self.assertEqual(reply['flow']['completed'],6)
        self.assertEqual(len(self.device.actions),6)
        self.assertEqual(self.device.actions[1][0],'ui.swipe')
        self.assertIn('timings_ms',json.loads((self.s.run/'steps.json').read_text()))

    def test_setup_skips_verified_selection_and_refuses_implicit_changes(self):
        self.train_stage()
        self.setup_debug_device(selected=8)
        for cmd in (['navigate','stage'], ['run','@stage'], ['ensure','stage','lower.debug']):
            with self.assertRaises(ValueError):
                self.do(cmd)
        self.assertFalse(self.device.actions)
        reply = self.do(['ensure','stage','home.milo'])
        self.assertEqual(reply['flow']['setting'],'already_selected')
        self.assertEqual(len(self.device.actions),5)

    def test_setup_stops_on_unknown_or_unchanged_value(self):
        self.train_stage()
        self.setup_debug_device(selected=6)
        with self.assertRaisesRegex(ValueError,'Unknown current value'):
            self.do(['ensure','stage','home.milo'])
        self.assertEqual(len(self.device.actions),3)
        self.s.finish()
        self.start()
        self.setup_debug_device(apply=False)
        with self.assertRaisesRegex(ValueError,'unverified'):
            self.do(['ensure','stage','home.milo'])
        self.assertEqual(len(self.device.actions),4)
        self.assertEqual(self.s.flow_progress['step'],'@stage')

    def test_named_navigation_flow_survives_update(self):
        self.train_stage()
        self.setup_debug_device()
        result = self.do(['navigate','open_debug'])
        self.assertEqual(result['screen'],'debug')
        self.assertEqual(result['flow']['completed'],3)
        self.s.finish()
        self.build['build'] = '8'
        self.start()
        self.assertIn('stage', self.do(['flows']))
        self.assertFalse(self.device.actions)
