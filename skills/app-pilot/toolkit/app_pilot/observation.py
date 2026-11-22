"""Semantic observations and bounded waits; uncertainty never proves absence."""
import math
import time
from .core import QAError, process_deadline


def matches_selector(node, selector):
    identifier = node.get('identifier', node.get('resource-id', ''))
    if selector.get('identifier') and identifier != selector['identifier']:
        return False
    if selector.get('ref') and node.get('ref') != selector['ref']:
        return False
    wanted = selector.get('text')
    if not wanted:
        return True
    texts = [str(node[key]) for key in ('text', 'label', 'name', 'value', 'content-desc')
             if node.get(key) is not None]
    return any(value == wanted if selector.get('exact') else wanted in value for value in texts)


def inspection_complete(tree):
    """A completed zero-match query needs evidence of a nonempty source hierarchy."""
    count = tree.get('inspected_count', 0) if isinstance(tree, dict) else 0
    return (isinstance(count, int) and not isinstance(count, bool) and count > 0
            and tree.get('inspection_complete') is True and not tree.get('truncated', False))


def observe(tree, selector):
    if not any(selector.get(key) for key in ('text', 'identifier', 'ref')):
        raise QAError('invalid_argument', 'Provide --text, --identifier or --ref; screen names are not guessed')
    nodes = tree.get('elements') if isinstance(tree, dict) else None
    complete = inspection_complete(tree)
    available = isinstance(nodes, list) and (bool(nodes) or complete) and tree.get('tree_status') != 'unavailable'
    matches = [node for node in nodes or [] if isinstance(node, dict) and matches_selector(node, selector)]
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
    viewport = isinstance(tree, dict) and tree.get('scope') == 'viewport'
    absence = available and not tree.get('truncated', False) and (complete if viewport else True) and (not matches or visible is False)
    return {'tree_status': 'available' if available else 'unavailable',
            'matches': matches[:20], 'match_count': len(matches), 'visible': visible,
            'absence_confirmed': absence, 'absence_scope': 'viewport accessibility' if viewport else 'accessibility hierarchy', 'truncated': bool(tree.get('truncated', False)) if isinstance(tree, dict) else False,
            'diagnostics': tree.get('diagnostics', {}) if isinstance(tree, dict) else {},
            'note': 'No data or non-hittable elements cannot alone establish invisibility'}


def condition_met(tree, observation, mode):
    if mode == 'visible':
        return observation['visible'] is True
    if mode == 'absent':
        return observation['absence_confirmed'] is True
    return (tree.get('scope') == 'viewport' and observation['tree_status'] == 'available'
            and any(node.get('visible') is not False and
                    (node.get('in_viewport') is True or node.get('hittable') is True)
                    for node in observation['matches']))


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
        native_wait = getattr(type(backend), 'wait_screen', None)
        if native_wait is not None:
            return backend.wait_screen(selector, app, mode, timeout, interval)
        while True:
            attempts += 1
            try:
                arguments = {key: value for key, value in selector.items() if value is not None}
                if app:
                    arguments['app'] = app
                tree = backend.execute('ui.screen', arguments)
                last = observe(tree, selector)
            except QAError as error:
                if error.code == 'inspection_timeout' and attempts > 1:
                    details = dict(error.details or {}, attempts=attempts, condition=mode,
                                   previous_observation=last)
                    raise QAError(error.code, 'UI wait ended during a later inspection; earlier attempts did not verify the condition', details) from error
                if error.code != 'timeout':
                    raise
                last = {'tree_status': 'unavailable', 'error': error.as_dict()}
            if last.get('tree_status') == 'available' and condition_met(tree, last, mode):
                return dict(last, attempts=attempts, condition=mode)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise QAError('wait_timeout', 'Requested UI condition was not verified within the deadline',
                              {'attempts': attempts, 'condition': mode, 'last_observation': last})
            time.sleep(min(interval, remaining))
