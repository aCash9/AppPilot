"""Derived application graph. Device files are the sole authority for input."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .navigation import edge_cost, MAX_STEPS, saved_layouts


def projection(memory):
    scope = memory['scope']
    screens = memory['screens']
    edges = []
    for source, screen in screens.items():
        for action, item in screen['controls'].items():
            dest = item.get('to')
            if dest not in screens:
                continue
            edges.append(dict(source=source, action=action, target=dest,
                              conditional='_restored_' in action, cost=edge_cost(action, item),
                              status=item.get('status', 'verified'),
                              **{k: item[k] for k in ('successes', 'failures', 'last_verified',
                                                       'mean_ms', 'history') if k in item}))
    return dict(platform=scope['device'].split(':')[0], zoom=scope['zoom'],
                nodes=sorted(screens), edges=edges, observations=len(memory.get('observations', {})))


def export_map(state, app):
    """Render a single offline snapshot on request. No runner or device required."""
    devices = {}
    for key, memory in saved_layouts(state, app):
        try:
            devices[key] = projection(memory)
        except (KeyError, TypeError, AttributeError, ValueError):
            continue
    if not devices:
        raise ValueError('No saved navigation memory for this app ID')
    template = Path(__file__).with_name('map.html').read_text(encoding='utf-8')
    graph = dict(app=app, devices=devices, limit=MAX_STEPS)
    html = template.replace('__GRAPH__', json.dumps(graph).replace('<', r'\u003c'))
    root = state/'maps'/hashlib.sha256(app.encode()).hexdigest()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = root/'index.html'
    with tempfile.NamedTemporaryFile('w', dir=root, delete=False, encoding='utf-8') as out:
        try:
            out.write(html)
            out.close()
            os.replace(out.name, target)
        finally:
            Path(out.name).unlink(missing_ok=True)
    return target
