"""Semantic observations and bounded waits; uncertainty never proves absence."""
import math
import time
from .core import QAError, process_deadline


def observe(tree, selector):
    if not any(selector.get(key) for key in ('text', 'identifier', 'ref')):
        raise QAError('invalid_argument', 'Provide --text, --identifier or --ref; screen names are not guessed')
    nodes = tree.get('elements') if isinstance(tree, dict) else None
    available = isinstance(nodes, list) and bool(nodes) and tree.get('tree_status') != 'unavailable'
    matches = []
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        identifier = node.get('identifier', node.get('resource-id', ''))
        texts = [str(node[key]) if node.get(key) is not None else '' for key in ('text', 'label', 'name', 'value', 'content-desc')]
        wanted = selector.get('text')
        if wanted and not any((value == wanted if selector.get('exact') else wanted in value) for value in texts):
            continue
        if selector.get('identifier') and identifier != selector['identifier']:
            continue
        if selector.get('ref') and node.get('ref') != selector['ref']:
            continue
        matches.append(node)
    visibility = []
    for node in matches:
        explicit = node.get('visible', node.get('visible-to-user', node.get('displayed')))
        if isinstance(explicit, bool):
            visibility.append(explicit)
        elif explicit in ('true', 'false'):
            visibility.append(explicit == 'true')
        elif node.get('hittable') is True:
            visibility.append(True)
        else:
            # A label may be visible without being tappable, or occluded.
            visibility.append(None)
    visible = True if True in visibility else (False if visibility and all(v is False for v in visibility) else None)
    absence = available and not tree.get('truncated', False) and (not matches or visible is False)
    return {'tree_status': 'available' if available else 'unavailable',
            'matches': matches[:20], 'match_count': len(matches), 'visible': visible,
            'absence_confirmed': absence, 'truncated': bool(tree.get('truncated', False)) if isinstance(tree, dict) else False,
            'diagnostics': tree.get('diagnostics', {}) if isinstance(tree, dict) else {},
            'note': 'No data or non-hittable elements cannot alone establish invisibility'}


def wait_for(backend, selector, app=None, mode='visible', timeout=30, interval=1):
    for name, value, low, high in [('timeout', timeout, 0.001, 300), ('interval', interval, 0.001, 10)]:
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not low <= value <= high:
            raise QAError('invalid_argument', name + ' is outside its bounded range')
    if mode not in ('visible', 'present', 'absent'):
        raise QAError('invalid_argument', 'Unknown observation condition')
    observe({'elements': []}, selector)  # Validate selectors before contacting a device.
    deadline = time.monotonic() + timeout
    last = {'tree_status': 'unavailable'}
    attempts = 0
    with process_deadline(timeout):
        while True:
            attempts += 1
            try:
                tree = backend.execute('ui.tree', {'app': app} if app else {})
                last = observe(tree, selector)
            except QAError as error:
                if error.code != 'timeout':
                    raise
                last = {'tree_status': 'unavailable', 'error': error.as_dict()}
            success = (last.get('visible') is True if mode == 'visible' else
                       last.get('absence_confirmed') is True if mode == 'absent' else
                       last.get('tree_status') == 'available' and last.get('match_count', 0) > 0)
            if success:
                return dict(last, attempts=attempts, condition=mode)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise QAError('wait_timeout', 'Requested UI condition was not verified within the deadline',
                              {'attempts': attempts, 'condition': mode, 'last_observation': last})
            time.sleep(min(interval, remaining))
