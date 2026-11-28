"""Correlate existing viewport observations with a single successful ref tap."""
from collections import Counter
from contextlib import contextmanager
import fcntl
import hashlib
import json
import time
import uuid

from .core import atomic_json
from .observation import inspection_complete


def digest(key, value):
    return hashlib.sha256((key + '\0' + value).encode()).hexdigest()


def snapshot(tree, device):
    if (not isinstance(tree, dict) or tree.get('scope') != 'viewport' or not inspection_complete(tree)
            or tree.get('activated_requested_app') or not isinstance(tree.get('elements'), list)):
        return None
    counts, refs = Counter(), {}
    for node in tree['elements']:
        if node.get('visible') is False or node.get('in_viewport') is False:
            continue
        labels = ('label',) if device.startswith('ios-sim:') else ('text', 'content-desc')
        keys = {digest('text', node[k]) for k in labels if isinstance(node.get(k), str) and 0 < len(node[k]) <= 256}
        identifier = node.get('identifier') or node.get('resource-id')
        if isinstance(identifier, str) and 0 < len(identifier) <= 256:
            keys.add(digest('identifier', identifier))
        counts.update(keys)
        if node.get('ref'):
            refs[node['ref']] = None if node['ref'] in refs else sorted(keys)
    return {'counts': counts, 'refs': refs}


@contextmanager
def locked(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


class Journal:
    def __init__(self, run_dir, device):
        self.run = run_dir
        self.device = device
        self.directory = run_dir / '.navigation' / digest('device', device)
        self.path = self.directory / 'state.json'
        self.token = uuid.uuid4().hex
        with locked(self.directory):
            self.previous = json.loads(self.path.read_text()) if self.path.exists() else {}
            # Fence crashed clients and overlapping operations before dispatch.
            self.overlap = self.previous.get('busy', False)
            atomic_json(self.path, {'token': self.token, 'busy': True})
        self.next = {}

    def finish(self):
        with locked(self.directory):
            if json.loads(self.path.read_text()).get('token') == self.token:
                atomic_json(self.path, self.next if not self.overlap else {})

    def observe(self, op, args, value):
        app = args.get('app')
        if not app or self.overlap:
            return None
        previous = self.previous
        if previous.get('app') != app or not 0 <= time.time() - previous.get('time', 0) <= 120:
            previous = {}
        pending = previous.get('pending')
        if op == 'ui.tap':
            pending = None
            before = previous.get('screen') or {}
            action = value.get('action', value)
            if isinstance(action, dict) and not action.get('activated_requested_app'):
                keys = before.get('refs', {}).get(args.get('ref')) or []
                targets = [k for k in keys if before['counts'].get(k) == 1]
                if targets:
                    pending = {'before': before['counts'], 'targets': targets}
            tree = value.get('screen')
        elif op == 'ui.screen' and not any(args.get(k) for k in ('identifier', 'text', 'ref')):
            tree = value
        else:
            return None
        after = snapshot(tree, self.device)
        self.next = {'app': app, 'time': time.time(), 'screen': after}
        if not after:
            if op == 'ui.tap' and tree is None and pending:
                self.next['pending'] = pending
                return {'status': 'awaiting_viewport', 'next': 'Inspect the resulting full viewport.'}
            if op == 'ui.tap':
                return {'status': 'uncaptured', 'reason': 'Requires a fresh full viewport and a unique semantic tap ref.'}
            return None
        if not pending:
            return {'status': 'uncaptured', 'reason': 'No attributable semantic ref.'} if op == 'ui.tap' else None
        destinations = [k for k, n in after['counts'].items() if n == 1 and k not in pending['before']]
        if not destinations:
            return {'status': 'uncaptured', 'reason': 'No new unique destination landmark.'}
        receipt = self.token
        record = dict(schema=1, app=app, device=self.device, targets=pending['targets'],
                      starts=[k for k, n in pending['before'].items() if n == 1], destinations=destinations)
        with locked(self.directory):
            if json.loads(self.path.read_text()).get('token') != self.token:
                return None
            atomic_json(self.run / 'observed-taps' / (receipt + '.json'), record)
        return {'status': 'review_navigation', 'receipt': receipt,
                'next': 'For safe navigation, save-observed-tap with static start, target and expected landmarks while on this screen; then share-route.'}
