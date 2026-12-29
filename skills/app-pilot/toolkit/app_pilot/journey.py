"""Durable checkpoints for verified, navigation-only journeys."""
import hashlib
import json
import re
import time
import uuid

from .core import QAError, atomic_json
from .pixels import require


def signature(session, steps):
    items = []
    for step in steps:
        source, key = step.split('.')
        control = session.screens[source]['controls'][key]
        screens = [session.screens[name] for name in (source, control['to'])]
        binding = {k: control[k] for k in ('coords', 'patch', 'guard', 'to') if k in control}
        items.append([step, binding, [[s['anchor'], s['digest']] for s in screens]])
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()


class Journey:
    def __init__(self, session, token, state):
        self.session = session
        self.state = state
        self.token = token
        root = session.run.parent.resolve()
        folder = root / token.split('.')[0]
        self.path = folder / 'journeys' / (token.split('.')[1]+'.json')
        require(self.path.resolve() == self.path, 'Invalid journey location')

    @classmethod
    def start(cls, session, steps, requested):
        session.validate_path(steps)
        token = session.run.name+'.'+uuid.uuid4().hex
        state = dict(scope=session.memory['scope'], signature=signature(session, steps),
                     steps=steps, requested=list(requested), checkpoints=[], phase='ready')
        job = cls(session, token, state)
        job.save()
        session.record('Started journey', actual=token)
        return job

    @classmethod
    def load(cls, session, token):
        require(isinstance(token, str) and re.fullmatch(
            r'[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}-[a-f0-9]{8}\.[a-f0-9]{32}', token),
            'Use the journey ID returned by AppPilot')
        job = cls(session, token, {})
        require(job.path.is_file(), 'Journey unavailable for this app')
        job.state = json.loads(job.path.read_text())
        require(job.state['scope'] == session.memory['scope'], 'Journey requires the original device, app and zoom')
        return job

    def save(self):
        atomic_json(self.path, self.state)

    def summary(self):
        state = self.state
        done = len(state['checkpoints'])
        total = len(state['steps'])
        result = dict(journey=self.token, manifest=str(self.path), phase=state['phase'],
                      completed=done, total=total, requested=state['requested'])
        if done:
            result['last_verified'] = state['checkpoints'][-1]
        if done < total:
            result.update(number=done+1, step=state['steps'][done], expected=state.get('expected'),
                          dispatched=state.get('dispatched', False))
        if state.get('stop'):
            result['stop'] = state['stop']
        return result

    def dispatching(self):
        # Write ahead of input. If the process dies after this point we must
        # never issue this step again, even when no acknowledgement survived.
        self.state['dispatched'] = True
        self.save()

    def checkpoint(self, recovered=False):
        state, session = self.state, self.session
        number = len(state['checkpoints'])+1
        require(session.ready and session.quiet is not False and session.identify() == state['expected'],
                'Destination unverified. Inspect before continuing.')
        point = dict(number=number, step=state['steps'][number-1], screen=state['expected'],
                     evidence_id=session.frame.path.stem, image=str(session.frame.path), recovered=recovered)
        state['checkpoints'].append(point)
        state.update(phase='complete' if number == len(state['steps']) else 'ready', dispatched=False)
        state.pop('stop', None)
        state.pop('expected', None)
        self.save()

    def run(self, resume=False):
        state, session = self.state, self.session
        steps = state['steps']
        require(state['phase'] != 'complete', 'Journey already complete')
        require(session.active_journey is None, 'Another journey is running')
        recovering = steps[len(state['checkpoints'])] if resume and state.get('dispatched') else None
        session.validate_path(steps, recovering=recovering)
        require(signature(session, steps) == state['signature'], 'Navigation map changed. Inspect before continuing.')
        started = time.monotonic()
        if resume:
            session.foreground()
            session.capture()
            require(session.quiet is not False and session.identify(), 'Inspect and resolve the current screen first')
            if state.get('dispatched') or (state.get('expected') and session.identify() == state['expected']):
                require(session.identify() == state['expected'],
                        'Step may have executed. Reach its expected destination manually. Never repeat the action.')
                require(not session.pending or session.pending[2] == state['expected'], 'Resolve unrelated pending input')
                session.learn()
                source, key = steps[len(state['checkpoints'])].split('.')
                session.restore_binding(session.screens[source]['controls'][key])
                self.checkpoint(recovered=True)
                session.record('Recovered destination', actual=state['checkpoints'][-1]['screen'])
            else:
                require(session.identify() == steps[len(state['checkpoints'])].split('.')[0],
                        'Restore the verified source before resuming')
        require(session.ready and not session.pending, 'Resolve pending input before starting a journey')
        session.active_journey = self
        try:
            while len(state['checkpoints']) < len(steps):
                step = steps[len(state['checkpoints'])]
                source, key = step.split('.')
                state.update(phase='running', dispatched=False, expected=session.screens[source]['controls'][key]['to'])
                state.pop('stop', None)
                self.save()
                session.flow_progress = self.summary()
                session.navigate(step)
                self.checkpoint()
        except (ValueError, OSError, RuntimeError, KeyError, TypeError, QAError) as error:
            state.update(phase='paused', stop=dict(reason=str(error), screen=session.identify() if session.ready else None,
                         image=str(session.frame.path) if session.frame else None, uncertain=session.uncertain))
            self.save()
            session.paused.add(self.token)
            session.flow_progress = self.summary()
            raise
        finally:
            session.active_journey = None
        session.paused.discard(self.token)
        session.flow_progress = None
        progress = self.summary()
        progress['elapsed_ms'] = round((time.monotonic()-started)*1000)
        session.record('Completed flow', actual=' → '.join(state['requested']), flow=progress)
        return dict(session.view(), flow=progress, checkpoints=state['checkpoints'])
