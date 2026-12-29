"""One screenshot session. Only explicitly named navigation can become replayable."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

from .core import QAError, atomic_json, process_deadline, validate_request, write_artifact
from .metadata import app_info
from .paths import state_root, start_run
from .pixels import Frame, require
from .navigation import infer_navigation, navigation_hints, paths, MAX_STEPS
from .journey import Journey
from .reporting import generate_report


class RestoredTab(ValueError):
    """Verified alternate destination. Strict regression paths must stop."""


def label(value):
    require(isinstance(value, str) and re.fullmatch('[a-z][a-z0-9_-]{0,63}', value),
            'Use a short static lowercase name')
    return value


class Session:
    def __init__(self, backend, device, app, feature, zoom=None):
        self.backend, self.device, self.app, self.feature = backend, device, app, feature
        self.zoom = label(zoom) if zoom is not None else None
        self.phone = device.startswith('iphone:')
        self.ios = self.phone or device.startswith('ios-sim:')
        self.frame = self.pending = self.memory = None
        self.ready = False
        self.events = []
        self.counts = dict(captures=0, inputs=0, verified=0, learned=0, replayed=0, skipped=0, observed=0, automatic=0)
        self.run = Path(start_run(app)['directory'])
        backend.session_dir = self.run
        self.environment = dict(app=app, device=device)
        self.chain = []
        self.started = time.monotonic()
        self.device_seconds = self.idle_seconds = 0.0
        self.flow_progress = None
        self.active_journey = None
        self.paused = set()
        self.evidence = {}
        self.lock = None
        self.candidate = None
        self.uncertain = False
        self.quiet = None

    @contextmanager
    def device_time(self):
        start = time.monotonic()
        try:
            yield
        finally:
            self.device_seconds += time.monotonic() - start

    def device_call(self, operation, args):
        with self.device_time():
            return self.backend.execute(operation, args)

    def record(self, name, status='executed', actual='', expected='', **details):
        evidence = details.pop('evidence', [str(self.frame.path.relative_to(self.run))] if self.frame else [])
        if self.active_journey:
            details['journey'] = self.active_journey.token
            details['number'] = len(self.active_journey.state['checkpoints']) + 1
        self.events.append(dict(name=name, status=status, actual=actual, expected=expected,
                                evidence=evidence, elapsed_ms=round((time.monotonic()-self.started)*1000),
                                **details))
        self.snapshot()

    def snapshot(self, final=False):
        state = 'finished' if final else 'partial'
        elapsed = time.monotonic()-self.started
        times = dict(device=self.device_seconds, awaiting_request=self.idle_seconds,
                     engine=max(0, elapsed-self.device_seconds-self.idle_seconds))
        atomic_json(self.run/'steps.json', dict(environment=dict(self.environment, session=state), steps=self.events,
                                                timings_ms={k:round(v*1000) for k,v in times.items()}))
        if self.active_journey and not final:
            # The journal and checkpoint manifest remain durable. Render the
            # full Markdown once at completion, pause or shutdown.
            return
        # Keep the last complete report even if a terminal disappears mid-command.
        token = uuid.uuid4().hex
        report = self.run/('.report-'+token)
        metrics = self.run/('.metrics-'+token)
        try:
            generate_report(self.run/'steps.json', report, self.feature)
            summary = f'# Session metrics ({state})\n\nElapsed {time.monotonic()-self.started:.2f}s\n\n'
            summary += (f'- Device calls {times["device"]:.2f}s\n- Awaiting next request {times["awaiting_request"]:.2f}s\n'
                        f'- Local processing and waits {times["engine"]:.2f}s\n')
            summary += ''.join(f'- {key.capitalize()} {value}\n' for key, value in self.counts.items())
            write_artifact(metrics, summary.encode())
            report.replace(self.run/'report.md')
            metrics.replace(self.run/'developer-metrics.md')
        finally:
            report.unlink(missing_ok=True)
            metrics.unlink(missing_ok=True)

    def foreground(self):
        if self.phone:
            # The signed test checks the target on-device before input and around capture.
            return
        info = self.device_call('apps.foreground', {'app': self.app})
        require(info.get('foreground') is True if self.ios else info.get('app') == self.app,
                'Bring the selected app to the foreground and inspect again')

    def open(self):
        key = hashlib.sha256(self.device.encode()).hexdigest()
        root = state_root()/'visual'/key
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = (root/'lock').open('a+')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.seek(0)
            owner = self.lock.read(256) or 'older session'
            self.lock.close()
            raise QAError('device_busy', f'Device reserved by {owner}. Finish that session or wait for idle expiry. No input sent.')
        self.lock.truncate(0)
        self.lock.write(f'PID {os.getpid()}, run {self.run.name}')
        self.lock.flush()
        with self.device_time():
            self.build = app_info(self.backend, self.device, self.app)
        self.environment.update(self.build)
        self.foreground()
        size = self.device_call('screen.size', {})
        self.scale = size['scale'] if self.ios else 1
        self.size = (size['pixel_width'], size['pixel_height']) if self.ios else (size['width'], size['height'])
        # Logical viewport reflects display zoom. Input coordinates still use PNG pixels.
        density = self.scale
        if not self.ios and hasattr(self.backend, 'shell'):
            with self.device_time():
                values = re.findall(r'density:\s*(\d+)', self.backend.shell('wm', 'density'))
            require(values and int(values[-1]) > 0, 'Cannot determine Android display density')
            density = int(values[-1]) / 160
        layout = [round(n / density, 2) for n in self.size]
        scope = dict(device=self.device, app=self.app, zoom=dict(viewport=layout, profile=self.zoom))
        key = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
        self.path = root/(key+'.json')
        if not self.path.exists() and self.ios and self.zoom is None:
            # Old Android maps lack density. Never guess which zoom they represent.
            for path in sorted(root.glob('*.json'), key=lambda f: f.stat().st_mtime_ns, reverse=True):
                try:
                    old = json.loads(path.read_text())
                except (ValueError, OSError):
                    continue
                legacy = old.get('scope', {}) if isinstance(old, dict) else {}
                if (isinstance(legacy, dict) and legacy.get('device') == self.device and
                        legacy.get('app') == self.app and legacy.get('size') == list(self.size) and
                        legacy.get('scale') == density and isinstance(old.get('screens'), dict) and
                        isinstance(old.get('routes'), dict)):
                    old['scope'] = scope
                    atomic_json(self.path, old)
                    break
        self.memory = json.loads(self.path.read_text()) if self.path.exists() else dict(scope=scope, screens={}, routes={})
        require(self.memory['scope'] == scope, 'Map belongs to another target')
        self.flows = self.memory.setdefault('flows', {})
        self.settings = self.memory.setdefault('settings', {})
        self.observations = self.memory.setdefault('observations', {})
        self.routes = self.memory['routes']
        self.screens = self.memory['screens']
        self.action_ms = None
        self.capture()
        self.record('Start', actual='Selected installed build')
        here = self.identify()
        journeys = {key: steps for key, steps in self.routes.items()
                    if here and steps and steps[0].startswith(here+'.')}
        return dict(layout=self.path.stem[:7],
                    hints=navigation_hints(state_root(), self.app, self.path, self.screens, here)[:12],
                    run=str(self.run), build=self.build, zoom=scope['zoom'], flows=sorted(self.flows),
                    reachable=paths(self.screens, here), observations=len(self.observations),
                    screens=sorted(self.screens), journeys=dict(list(journeys.items())[-8:]), **self.view())

    def persist(self):
        atomic_json(self.path, self.memory)

    def outcome(self, item, status):
        now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        if item.get('status') != status:
            history = item.setdefault('history', [])
            history.append(dict(at=now, status=status))
            del history[:-20]
        item['status'] = status
        if status == 'verified':
            item['successes'] = item.get('successes', 0) + 1
            item['last_verified'] = now
            if self.action_ms is not None:
                ms = self.action_ms
                count = item.get('samples', 0)
                item['mean_ms'] = round((item.get('mean_ms', 0)*count+ms)/(count+1))
                item['samples'] = count+1
        else:
            item['failures'] = item.get('failures', 0) + 1

    def restore_binding(self, item):
        # A recovered destination clears quarantine, without inventing timing.
        if item.get('status') == 'blocked':
            item['status'] = 'verified'
            history = item.setdefault('history', [])
            history.append(dict(at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), status='recovered'))
            del history[:-20]
            self.persist()

    def capture(self):
        self.ready = False
        path = self.run/'evidence'/(uuid.uuid4().hex+'.png')
        self.device_call('screen.screenshot', {'path': str(path)})
        frame = Frame(path)
        require(frame.size == self.size, 'Display size changed. Start a new run')
        self.frame = frame
        self.evidence[path.stem] = path
        self.quiet = getattr(self.backend, 'quiet', None)
        self.counts['captures'] += 1
        self.ready = True
        self.uncertain = False

    def identify(self):
        matches = [name for name, screen in self.screens.items()
                   if self.frame.region(screen['anchor']) == screen['digest']]
        return matches[0] if len(matches) == 1 else None

    def view(self):
        name = self.identify()
        result = dict(image=str(self.frame.path), evidence_id=self.frame.path.stem, pixels=self.size, screen=name, quiet=self.quiet,
                    controls=list(self.screens[name]['controls']) if name else [],
                    pending=self.pending and (self.pending[2] or 'mark destination'))

        if name:
            result['destinations'] = {key: item.get('to') for key,item in self.screens[name]['controls'].items()}
        if self.pending and self.pending[2] in self.screens:
            result['next'] = ['wait', self.pending[2]]
        elif self.pending:
            result['next'] = 'Inspect the PNG. If loading, send ["settle"]. If verified, mark the destination. Do not tap again.'
        if self.candidate:
            source, before, _ = self.candidate
            result['candidate'] = dict(source=source, before=str(before.path))
            result['next'] = 'Observation saved. Continue normally. Optional: '+self.classification()
        return result

    def classification(self):
        extra = '' if self.candidate[0] else ',"source",sourceAnchor'
        return ('Inspect both images. For verified static navigation send '
                '["confirm","control","destination",destinationAnchor'+extra+']. '
                'Use [left,top,width,height] landmarks. For other actions send ["skip"].')

    def point(self, x, y):
        require(type(x) is int and type(y) is int and 0 <= x < self.size[0] and 0 <= y < self.size[1],
                'Use original screenshot pixel coordinates inside the display')
        return int(x/self.scale), int(y/self.scale)

    def target(self, coords, frame=None):
        require(isinstance(coords, list) and len(coords) in (2, 4), 'Use a tap point or swipe endpoints')
        for x, y in zip(coords[::2], coords[1::2]):
            self.point(x, y)
        x, y = coords[:2]
        left, top = max(0, x-24), max(0, y-24)
        box = [left, top, min(49, self.size[0]-left), min(49, self.size[1]-top)]
        return dict(coords=coords, patch=(frame or self.frame).region(box))

    def mark(self, name, anchor, controls):
        require(self.ready, 'Inspect a fresh screenshot with see before mapping')
        label(name)
        if self.pending:
            require(name != self.pending[0] and self.pending[2] in (None, name),
                    'Unexpected destination. Discard the pending action before mapping a different screen')
        self.foreground()
        if anchor is None:
            anchor = self.screens[name]['anchor']
        digest = self.frame.region(anchor)
        old = self.screens.get(name)
        require(not old or (anchor == old['anchor'] and digest == old['digest']),
                'Existing screen changed. Use a distinct variant name')
        require(isinstance(controls, dict), 'Expected named controls')
        items = dict(old['controls']) if old else {}
        for key, coords in controls.items():
            target = self.target(coords)
            prior = items.get(label(key))
            require(not prior or all(prior.get(k) == v for k, v in target.items()),
                    'Control changed. Inspect and use a new name')
            items.setdefault(key, target)
        self.capture()
        require(self.quiet is not False, 'Screen still moving. Settle before mapping')
        require(self.frame.region(anchor) == digest and
                all(self.target(coords)['patch'] == items[key]['patch'] for key, coords in controls.items()),
                'Screen changed during mapping. Inspect a fresh screenshot')
        require(all(n == name or self.frame.region(s['anchor']) != s['digest']
                    for n, s in self.screens.items()), 'Ambiguous screen. Choose distinct landmarks')
        self.screens[name] = dict(anchor=anchor, digest=digest, controls=items)
        self.persist()
        if self.pending:
            self.pending = (*self.pending[:2], name)
        self.learn()
        self.record('Mapped '+name)
        return self.view()

    def learn(self):
        if self.pending and self.quiet is not False and self.pending[2] and self.identify() == self.pending[2]:
            source, key, dest = self.pending
            self.foreground()
            control = self.screens[source]['controls'][key]
            self.counts['verified'] += 1
            known = 'to' in control
            self.counts['replayed' if known else 'learned'] += 1
            control['to'] = dest
            self.outcome(control, 'verified')
            self.action_ms = None
            if self.chain and self.chain[-1][1] != source:
                self.chain.clear()
            self.chain.append((source+'.'+key, dest))
            steps = [component for component, _ in self.chain[-MAX_STEPS:]]
            route = hashlib.sha256(json.dumps(steps).encode()).hexdigest()[:16]
            # A replay already has its complete durable manifest. Avoid
            # writing a new reusable prefix at every step of a long run.
            if self.active_journey and known and route not in self.routes:
                route = None
            else:
                self.routes[route] = steps
            self.persist()
            self.pending = None
            self.record('Verified '+source+'.'+key, actual=dest, route=route)

    def observe(self, op, before, source):
        # Aggregate only opaque visual context. Never store input coordinates,
        # text, full frames or any actionable data in this part of the graph.
        width, height = self.size
        band = [0, height//12, width, max(1, height//12)]
        def node(frame, name):
            return name or 'view-'+frame.region(band)[:24]
        entry = dict(source=node(before, source), action=op,
                     destination=node(self.frame, self.identify()))
        key = hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()[:24]
        count = self.observations.pop(key, {}).get('count', 0)
        self.observations[key] = dict(entry, count=count+1)
        if len(self.observations) > 512:
            del self.observations[next(iter(self.observations))]
        self.counts['observed'] += 1
        self.persist()

    def auto_learn(self, info):
        if not info or self.quiet is False:
            return
        source, before, coords = self.candidate
        proposal = infer_navigation(info, self.size, self.scale, coords, source, self.identify())
        if not proposal:
            return
        key, destination, anchor, origin, landmark, guard = proposal
        if destination in self.screens and self.identify() != destination:
            return
        try:
            prior = self.screens.get(source, {}).get('controls', {}).get(key, {})
            repair = prior.get('status') == 'stale' and prior.get('coords') != coords
            self.confirm(key, destination, anchor, origin, landmark, guard=guard, repair=repair)
        except ValueError as error:
            self.record('Automatic navigation withheld', actual=str(error))
            return
        self.counts['automatic'] += 1
        self.record('Automatic navigation', actual=key+' → '+destination)

    def act(self, op, *values, edge=None):
        require(self.ready, 'Inspect a fresh screenshot before input')
        require(not self.pending, 'Inspect and mark the destination or discard the pending transition')

        args = {'app': self.app}
        if op == 'type':
            text, = values
            require(isinstance(text, str) and text and text.isprintable(), 'Use single-line printable text')
            args['text'] = text
            operation = 'input.text'
        elif op == 'swipe':
            x1, y1, x2, y2 = values
            args['x1'], args['y1'] = self.point(x1, y1)
            args['x2'], args['y2'] = self.point(x2, y2)
            operation = 'ui.swipe'
        else:
            x, y = values
            args['x'], args['y'] = self.point(x, y)
            operation = 'ui.tap' if op == 'tap' else 'ui.long_press'
        validate_request(operation, args)
        self.foreground()
        self.candidate = None
        if not edge and op not in ('tap', 'swipe'):
            self.chain.clear()
        source = self.identify() if not edge and op in ('tap', 'swipe') else None
        before = self.frame
        self.ready = False
        self.uncertain = True
        name = edge[0]+'.'+edge[1] if edge else op
        self.record(name, 'blocked', 'Outcome unknown. Inspect before continuing.',
                    coordinates=list(values) if op != 'type' else [])
        if self.active_journey:
            self.active_journey.dispatching()
        self.action_ms = None
        started = time.monotonic()
        self.counts['inputs'] += 1
        try:
            result = self.device_call(operation, args)
        except QAError as error:
            if error.code == 'runner_not_trusted':
                self.events[-1].update(actual='iOS blocked the runner before input')
            raise
        require(not result.get('activated_requested_app'), 'App activation during action. Inspect before continuing')
        self.events[-1].update(status='executed', actual='Dispatched once')
        self.foreground()
        if not self.phone:
            time.sleep(.25)
        self.capture()
        self.action_ms = round((time.monotonic()-started)*1000)
        if not edge and op in ('tap', 'swipe'):
            self.candidate = (source, before, list(values))
        self.record('After '+name, candidate=bool(self.candidate), source=source)
        if self.candidate:
            self.observe(op, before, source)
            self.auto_learn(result.get('navigation'))
        if edge and edge[2] and self.identify() != edge[2] and result.get('navigation'):
            # A tab may restore a nested screen. Learn a separately verified
            # alternative, but never continue the original flow from it.
            info = result['navigation']
            proposal = infer_navigation(info, self.size, self.scale, values, edge[0], self.identify())
            if proposal and proposal[1] != edge[2] and proposal[0] != edge[1] and self.quiet is not False:
                self.candidate = (edge[0], before, list(values))
                self.observe(op, before, edge[0])
                self.auto_learn(info)
                require(not self.candidate and self.identify() == proposal[1],
                        'Unexpected tab destination. Inspect before continuing.')
                raise RestoredTab('Tab restored another destination. Inspect the current screen before continuing.')
        if edge:
            self.pending = edge
            self.learn()
        return self.view()

    def navigate(self, component, destination=None):
        require(isinstance(component, str), 'Use screen.control')
        source, key = component.split('.')
        item = self.screens[label(source)]['controls'][label(key)]
        dest = item.get('to') if destination is None else label(destination)
        require(item.get('status') != 'blocked', 'Blocked route. Inspect and verify the prior destination before reuse')
        require(source != dest and item.get('to', dest) == dest, 'Conflicting navigation destination')
        require(self.ready and not self.pending, 'Inspect or resolve previous action before navigation')
        self.foreground()
        self.capture()
        require(self.quiet is not False and self.identify() == source,
                'Source or control changed. Inspect the new screenshot')
        guard = item.get('guard')
        guarded = not guard or self.frame.region(guard['box']) == guard['digest']
        coords = item['coords']
        known = dest in self.screens
        if not guarded or self.target(coords)['patch'] != item['patch']:
            if item.get('to'):
                self.outcome(item, 'stale')
                self.persist()
            raise ValueError('Source or control changed. Inspect the new screenshot' if guarded
                             else 'Row label changed. Inspect before continuing')
        try:
            result = self.act('tap' if len(coords) == 2 else 'swipe', *coords, edge=(source, key, dest))
            if known and self.pending:
                return self.wait(dest)
            return result
        except RestoredTab:
            if item.get('to'):
                item['failures'] = item.get('failures', 0)+1
                self.persist()
            raise
        except (QAError, ValueError, OSError):
            if item.get('to'):
                self.outcome(item, 'blocked')
                self.persist()
            raise

    def validate_path(self, route, setting=None, recovering=None):
        require(0 < len(route) <= MAX_STEPS, f'Use 1–{MAX_STEPS} verified steps')
        expected = None
        for component in route:
            require(isinstance(component, str), 'Use screen.control')
            if component.startswith('@'):
                require(setting and component == '@'+setting, 'Use ensure for an explicitly requested setting')
                source = dest = self.settings[setting]['screen']
            else:
                require(component.count('.') == 1, 'Use screen.control')
                source, key = component.split('.')
                control = self.screens[label(source)]['controls'][label(key)]
                require(control.get('status') != 'blocked' or component == recovering,
                        'Blocked route. Verify the prior destination before reuse')
                dest = control.get('to')
                require(dest in self.screens, 'Missing verified destination for '+component)
            require(expected is None or source == expected, 'Disconnected route at '+component)
            expected = dest
        return expected

    def expand(self, route, setting=None, defining=False):
        steps = []
        for entry in route:
            require(isinstance(entry, str), 'Use a flow name or screen.control')
            if entry in self.flows:
                flow = self.flows[entry]
                require(not flow['setting'] or entry == setting, 'Use ensure for a requested setup flow')
                steps.extend(flow['steps'])
            else:
                require(defining or not entry.startswith('@'), 'Use ensure for a requested setup flow')
                steps.append(entry)
        return steps

    def save_flow(self, name, *steps):
        label(name)
        require(name not in self.flows, 'Name already used. Choose another flow name')
        if not steps:
            require(not self.pending and self.chain, 'Complete navigation before saving the current path')
            steps = [step for step, _ in self.chain]
        steps = self.expand(steps, defining=True)
        changes = [step for step in steps if step.startswith('@')]
        require(name not in self.settings or changes, 'Use the setting check for this setup name')
        require(not changes or changes == ['@'+name], 'One setting per setup flow. Match its name')
        end = self.validate_path(steps, name if changes else None)
        self.flows[name] = dict(steps=list(steps), setting=name if changes else None, end=end)
        self.persist()
        return self.flows[name]

    def remember_setting(self, name, box):
        # Only the agent can attest that this was a requested debug preference
        # and the changed pixels actually show the intended selected value.
        label(name)
        require(name not in self.settings and name not in self.flows, 'Setting name already used')
        require(self.ready and self.candidate,
                'Inspect the result of one explicit setting tap on a mapped screen first')
        source, before, coords = self.candidate
        require(source and len(coords) == 2 and self.identify() == source,
                'Setting must stay on the same uniquely recognized screen')
        old = before.region(box)
        selected = self.frame.region(box)
        require(old != selected, 'The selected-value region did not change')
        self.foreground()
        self.capture()
        require(self.quiet is not False and self.identify() == source and self.frame.region(box) == selected,
                'Selected value is unstable. Inspect before proceeding')
        self.settings[name] = dict(screen=source, box=box, before=old, selected=selected,
                                   target=self.target(coords, before))
        self.candidate = None
        self.chain.clear()
        self.persist()
        self.record('Recorded selected value '+name, actual=source)
        return dict(setting=name, screen=source)

    def ensure_setting(self, name):
        item = self.settings[name]
        self.foreground()
        self.capture()
        require(self.quiet is not False and self.identify() == item['screen'], 'Setting screen changed')
        current = self.frame.region(item['box'])
        if current == item['selected']:
            self.record('Already selected '+name, actual=item['screen'])
            return 'already_selected'
        target = item['target']
        require(current == item['before'] and self.target(target['coords']) == target,
                'Unknown current value or changed setting control. No setting input sent')
        self.chain.clear()
        self.act('tap', *target['coords'])
        self.candidate = None
        if self.quiet is False or self.frame.region(item['box']) != item['selected']:
            self.settle()
        require(self.quiet is not False and self.identify() == item['screen']
                and self.frame.region(item['box']) == item['selected'],
                'Setting change unverified. Inspect the result without repeating the tap')
        self.record('Verified selected value '+name, actual=item['screen'])
        return 'changed'

    def reach(self, destination):
        """Follow verified edges only. Replan solely on a proven alternate tab outcome."""
        label(destination)
        require(self.ready and not self.pending, 'Resolve the last action before navigation')
        if self.identify() == destination:
            self.foreground()
            self.capture()
            require(self.identify() == destination, 'Screen changed. Inspect before continuing.')
        visited = set()
        started = time.monotonic()
        while True:
            here = self.identify()
            require(here and self.quiet is not False, 'Current screen unknown or moving. Inspect before navigating.')
            if here == destination:
                elapsed = round((time.monotonic()-started)*1000)
                self.record('Reached '+destination, actual='Verified destination', inputs=len(visited))
                return dict(self.view(), inputs=len(visited), navigation_ms=elapsed)
            route = paths(self.screens, here).get(destination)
            require(route and here not in visited and len(visited)+len(route) <= MAX_STEPS,
                    'No verified path without repeating an action. Inspect before continuing.')
            self.validate_path(route)
            visited.add(here)
            try:
                self.navigate(route[0])
            except RestoredTab:
                self.record('Verified alternate tab', actual=self.identify())

    def replay(self, *route, setting=None):
        require(self.ready and not self.pending, 'Resolve the last action before replay')
        steps = self.expand(route, setting)
        if not setting:
            return Journey.start(self, steps, route).run()
        require(steps.count('@'+setting) == 1, 'Expected exactly one setting check')
        self.validate_path(steps, setting)
        started = time.monotonic()
        self.flow_progress = dict(completed=0, total=len(steps), requested=list(route))
        for component in steps:
            self.flow_progress['step'] = component
            if component.startswith('@'):
                self.flow_progress['setting'] = self.ensure_setting(setting)
            else:
                self.navigate(component)
            self.flow_progress['completed'] += 1
        progress, self.flow_progress = self.flow_progress, None
        progress['elapsed_ms'] = round((time.monotonic()-started)*1000)
        self.record('Completed flow', actual=' → '.join(route), flow=progress)
        return dict(self.view(), flow=progress)

    def ensure(self, name, *then):
        require(label(name) in self.flows and self.flows[name]['setting'] == name,
                'No verified setup flow for this setting. Inspect flows first')
        return self.replay(name, *then, setting=name)

    def navigate_request(self, name, *then):
        if isinstance(name,str) and name.count('.') == 1 and not then:
            source, key = name.split('.')
            if not self.screens[source]['controls'][key].get('to'):
                return self.navigate(name)
        return self.replay(name, *then)

    def confirm(self, key, destination, anchor, origin=None, landmark=None, *, guard=None, repair=False):
        # Native evidence or explicit classification is required. Never promote a raw
        # action just because it changed pixels or landed on a familiar page.
        require(self.candidate and self.ready, 'No completed tap or swipe to confirm')
        source, before, coords = self.candidate
        label(destination)
        if source is None:
            source = label(origin)
            require(source not in self.screens, 'Use a distinct name for the new source')
            digest = before.region(landmark)
            require(self.frame.region(landmark) != digest, 'Source landmark still present')
            items = {}
        else:
            require(origin is None and landmark is None, 'Source already mapped')
            items = self.screens[source]['controls']
        require(source != destination, 'Need distinct screens')
        target = self.target(coords, before)
        if guard:
            target['guard'] = dict(box=guard, digest=before.region(guard))
        prior = items.get(label(key))
        if repair:
            require(prior and prior.get('status') == 'stale' and prior.get('to') == destination
                    and (not prior.get('guard') or guard is not None) and self.identify() == destination
                    and len(prior['coords']) == len(coords)
                    and (self.target(prior['coords'], before)['patch'] != prior['patch']
                         or (prior.get('guard') and before.region(prior['guard']['box']) != prior['guard']['digest'])),
                    'Repair requires a stale unguarded control and its verified original destination')
            require(not any(k != key and v['coords'] == coords for k,v in items.items()),
                    'Ambiguous replacement control')
        require(repair or not prior or (prior.get('to', destination) == destination and
                              all(prior.get(k) == v for k, v in target.items())), 'Conflicting control')
        if self.identify() == destination or anchor is None:
            anchor = self.screens[destination]['anchor']
        require(self.frame.region(anchor) != before.region(anchor), 'Destination landmark already present')
        self.mark(destination, anchor, {})
        if source not in self.screens:
            require(self.frame.region(landmark) != digest, 'Source landmark still present')
            self.screens[source] = dict(anchor=landmark, digest=digest, controls=items)
        if repair:
            retired = self.memory.setdefault('retired', [])
            retired.append(dict(source=source, action=key, binding=dict(prior, status='retired')))
            del retired[:-64]
            items[key] = dict(target, history=prior.get('history', [])[:])
        items.setdefault(key, target)
        self.candidate = None
        self.pending = (source, key, destination)
        self.learn()
        return self.view()

    def settle(self, seconds=12):
        require(type(seconds) is int and 1 <= seconds <= 60, 'Use 1–60 seconds')
        end = time.monotonic()+seconds
        previous = self.frame
        quiet = False
        with process_deadline(seconds):
            for _ in range(8):
                if time.monotonic() >= end:
                    break
                self.foreground()
                time.sleep(.2)
                self.capture()
                quiet = self.quiet if self.quiet is not None else self.frame.similar(previous)
                if quiet:
                    break
                previous = self.frame
            else:
                quiet = False
        self.record('Visual settling', actual='Quiet frame' if quiet else 'Still changing')
        self.learn()
        return dict(self.view(), settled=quiet, verified=False,
                    note='Inspect the latest PNG. A quiet loading screen does not establish readiness.')

    def wait(self, screen, seconds=None):
        if seconds is None:
            seconds = 45 if self.phone else 5
        require(type(seconds) is int and 1 <= seconds <= 60, 'Use 1–60 seconds')
        if label(screen) not in self.screens:
            require(not self.pending or self.pending[2] in (None, screen), 'Unexpected destination name')
            return self.settle(seconds)
        end = time.monotonic()+seconds
        with process_deadline(seconds):
            while time.monotonic() < end:
                self.foreground()
                self.capture()
                if self.quiet is not False and self.identify() == screen:
                    self.foreground()
                    self.learn()
                    self.record('Reached '+screen)
                    return self.view()
                time.sleep(.15)
        raise ValueError('Screen not reached. Inspect before continuing')

    def handle(self, request):
        require(isinstance(request, list) and request, 'Send one JSON array')
        op, *args = request
        require(isinstance(op, str), 'Use a named operation')
        if self.candidate:
            if op == 'skip' or op == 'discard':
                self.counts['skipped'] += 1
                self.chain.clear()
                self.candidate = None
                self.record('Run-only action')
                if op == 'skip':
                    return self.view()
            elif op not in ('see','wait','settle','confirm','repair','graph','remember-setting','check','map','routes','flows','paths','observations'):
                self.candidate = None
                self.chain.clear()
        if op == 'see':
            self.foreground()
            self.capture()
            self.learn()
            self.record('Inspect')
            return self.view()
        if op == 'visit':
            require(args and self.ready and not self.pending, 'Provide destinations from a ready screen')
            here = self.identify()
            steps = []
            for target in args:
                segment = paths(self.screens, here).get(label(target))
                require(segment, 'No verified path to '+target)
                steps.extend(segment)
                require(len(steps) <= MAX_STEPS, 'Journey too long')
                here = target
            return Journey.start(self, steps, args).run()
        if op in ('journey','resume'):
            token, = args
            job = Journey.load(self, token)
            if op == 'journey':
                return dict(job.summary(), checkpoints=job.state['checkpoints'], steps=job.state['steps'])
            for checkpoint in job.state['checkpoints']:
                image = Path(checkpoint['image'])
                require(image.stem == checkpoint['evidence_id'] and image.suffix == '.png'
                        and image.parent.name == 'evidence' and image.resolve().parent.parent.parent == self.run.parent.resolve()
                        and image.is_file(), 'Missing checkpoint evidence')
                self.evidence[image.stem] = image
            return job.run(resume=True)
        if op == 'reach':
            return self.reach(*args)
        if op == 'graph':
            require(len(args) <= 1, 'Optional source screen')
            return dict(layout=self.path.stem[:7],
                        hints=navigation_hints(state_root(), self.app, self.path, self.screens, label(args[0]) if args else None))
        if op == 'verify-arrival':
            component, = args
            source, key = component.split('.')
            item = self.screens[label(source)]['controls'][label(key)]
            require(item.get('status') == 'blocked' and not self.pending, 'No blocked arrival to verify')
            self.foreground()
            self.capture()
            require(self.quiet is not False and self.identify() == item['to'], 'Destination not verified')
            self.restore_binding(item)
            return self.view()
        if op == 'repair':
            key, destination = args
            return self.confirm(key, destination, None, repair=True)
        if op == 'paths':
            return paths(self.screens, self.identify())
        if op == 'observations':
            return list(self.observations.values())[-20:]
        if op == 'flows':
            terms = set(re.findall('[a-z0-9]+', args[0].lower())) if args else set()
            return {name: flow for name, flow in self.flows.items()
                    if terms <= set(re.findall('[a-z0-9]+', ' '.join([name]+flow['steps'])))}
        if op == 'routes':
            return {key: steps for key, steps in self.routes.items()
                    if not args or any(args[0] in step for step in steps)}
        if op == 'play':
            route, = args
            return self.replay(*self.routes[route])
        if op == 'discard':
            self.candidate = None
            self.chain.clear()
            self.pending = None
            self.ready = False
            return dict(next='see')
        if op == 'map':
            return {s: {k: v.get('to') for k, v in screen['controls'].items()}
                    for s, screen in self.screens.items() if not args or args[0] in s or
                    any(args[0] in k for k in screen['controls'])}
        if op in ('tap', 'swipe') and len(args) == (2 if op == 'tap' else 4) and self.ready:
            # Exact matches to one previously classified navigation control
            # use the same live checks and learning path as named navigation.
            source = self.identify()
            if source:
                matches = [key for key, item in self.screens[source]['controls'].items()
                           if item['coords'] == args and all(type(i) is int for i in args)]
                require(len(matches) <= 1, 'Multiple destinations for this tab. Use reach with the intended screen.')
                if len(matches) == 1:
                    return self.navigate(source+'.'+matches[0])
        if op in ('tap', 'hold', 'swipe', 'type'):
            return self.act(op, *args)
        if op == 'check':
            require(len(args) in (3,4), 'Give status, expected, actual and optional evidence ID or list')
            status, expected, actual = args[:3]
            ids = args[3] if len(args) == 4 else [self.frame.path.stem]
            if isinstance(ids, str):
                ids = [ids]
            require(isinstance(ids, list) and ids and all(isinstance(i,str) and i in self.evidence and
                    self.evidence[i].is_file() for i in ids), 'Use returned evidence IDs from this run or resumed journey')
            require(status in ('passed', 'failed', 'blocked', 'not-run') and
                    all(isinstance(v, str) and v.strip() for v in (expected, actual)), 'Give verdict, expected and actual')
            require(status in ('blocked', 'not-run') or self.ready,
                    'Inspect a new screenshot before judging the feature')
            self.record('Feature check', status, actual, expected, evidence_ids=ids,
                        evidence=[os.path.relpath(self.evidence[i], self.run) for i in ids])
            return dict(recorded=status, evidence_ids=ids)
        return {'save-flow': self.save_flow, 'remember-setting': self.remember_setting,
                'ensure': self.ensure, 'navigate': self.navigate_request, 'settle': self.settle, 'confirm': self.confirm, 'mark': self.mark, 'go': self.navigate, 'run': self.replay, 'wait': self.wait}[op](*args)

    def finish(self):
        try:
            if self.ios:
                with self.device_time():
                    self.backend.close_session()
        except (QAError, OSError) as error:
            self.record('Runner shutdown', 'blocked', str(error))
        finally:
            if self.lock:
                self.lock.close()
        for token in sorted(self.paused):
            self.record('Journey incomplete', 'blocked', token)
        if self.pending:
            self.record('Unverified destination', 'blocked', expected=self.pending[2] or 'Unknown')
        if not self.events:
            self.record('Session incomplete', 'blocked')
        unresolved = int(bool(self.pending))
        self.counts['unclassified'] = int(bool(self.candidate))
        if self.candidate:
            self.record('Observation only', 'not-run', 'No verified reusable control. No replay allowed.')
        self.snapshot(final=True)
        return dict(learning=dict(incomplete=bool(unresolved), **self.counts), report=str(self.run/'report.md'), metrics=str(self.run/'developer-metrics.md'))
