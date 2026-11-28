"""Portable, reviewed navigation routes. Run evidence stays local."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import uuid

from .core import QAError, atomic_json
from .metadata import app_info
from .observation import inspection_complete
from .transitions import execute, path_for, validate_selectors


def invalid(message):
    raise QAError('invalid_catalog', message)


def read(path):
    if path.stat().st_size > 128 * 1024:
        invalid('Navigation record exceeds 128 KiB')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict) or value.get('schema') != 1:
        invalid('Unsupported navigation record')
    return value


def scope(options):
    platform = options.device.split(':', 1)[0]
    path_for(options.device, options.app, 'scope')
    base = options.project.expanduser().resolve()
    if not base.is_dir():
        invalid('Select an existing app project directory')
    root = base / '.app-pilot' / platform / options.app
    return root


def checked(root, relative):
    path = root / relative
    if path.resolve() != path:
        invalid('Catalog paths must stay in the selected project without symlink redirection')
    return path


def named(options, name):
    path_for(options.device, options.app, name)
    return name


def publish(path, value):
    # Publish complete files exclusively. Identical proposals can safely race.
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8') as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + '\n', encoding='utf-8')
        try:
            os.link(temporary, path)
        except FileExistsError:
            if read(path) != value:
                invalid('Catalog name already has different content. Review the existing file or choose a new name.')
    finally:
        temporary.unlink(missing_ok=True)


def selectors(edge):
    values = [edge.get(key) for key in ('start', 'target', 'expected')]
    validate_selectors(values)
    return values


def validate_chain(edges):
    if not 1 <= len(edges) <= 32:
        invalid('A route requires 1..32 navigation taps')
    landmarks = []
    for edge in edges:
        start, _, expected = selectors(edge)
        if landmarks and landmarks[-1] != start:
            invalid('Adjacent taps must share the same screen landmark')
        if not landmarks:
            landmarks.append(start)
        if expected in landmarks:
            invalid('Each checkpoint must have a distinct landmark')
        landmarks.append(expected)
    return landmarks


def share(options):
    root = scope(options)
    route_name = named(options, options.name)
    if not 1 <= len(options.via) <= 32:
        invalid('Specify 1..32 locally verified taps')
    edges = []
    for name in options.via:
        record = read(path_for(options.device, options.app, name))
        start, target, expected = selectors(record)
        edges.append(dict(schema=1, start=start, target=target, expected=expected,
                          build=record.get('build'), version=record.get('version')))
    validate_chain(edges)
    ids = [hashlib.sha256(json.dumps(edge, sort_keys=True).encode()).hexdigest() for edge in edges]
    route = dict(schema=1, name=route_name, aliases=options.alias, edges=ids,
                 expectation=options.expectation, source=options.source)
    validate_route(options, route)
    destination = checked(root, 'routes/' + route_name + '.json')
    if destination.exists() and read(destination) != route:
        invalid('Route already exists. Review the existing route or choose a new name.')
    for key, edge in zip(ids, edges):
        publish(checked(root, 'edges/' + key + '.json'), edge)
    publish(destination, route)
    return {'path': str(destination), 'taps': len(edges), 'review_required_before_sharing': True}


def validate_route(options, route):
    named(options, route.get('name', ''))
    ids = route.get('edges')
    if not isinstance(ids, list) or not 1 <= len(ids) <= 32 or any(
            not isinstance(key, str) or not re.fullmatch('[0-9a-f]{64}', key) for key in ids):
        invalid('Invalid route edge references')
    aliases = route.get('aliases')
    if not isinstance(aliases, list) or len(aliases) > 16 or any(
            not isinstance(a, str) or not 0 < len(a.strip()) <= 128 for a in aliases):
        invalid('Invalid route aliases')
    expectation, source = route.get('expectation'), route.get('source')
    if any(v is not None and (not isinstance(v, str) or not 0 < len(v.strip()) <= 1024)
           for v in (expectation, source)) or bool(expectation) != bool(source):
        invalid('A team expectation requires a short description and a source')


def words(value):
    return set(re.findall(r'\w+', value.casefold().replace('_', ' ')))


def find(options):
    root = scope(options)
    query = words(options.goal)
    if not query:
        invalid('Supply a feature name or alias')
    matches = []
    for path in sorted(checked(root, 'routes').glob('*.json')):
        route = read(checked(root, 'routes/' + path.name))
        validate_route(options, route)
        if route['name'] != path.stem:
            invalid('Route name must match its filename')
        terms = [words(label) for label in [route['name'], *route['aliases']]]
        if any(query <= term for term in terms):
            matches.append({'name': route['name'], 'taps': len(route['edges']),
                            'expectation': route.get('expectation'), 'source': route.get('source')})
    return {'routes': matches}


def active(backend, device, app):
    info = backend.execute('apps.foreground', {'app': app})
    if device.startswith('ios-sim:'):
        return info.get('foreground') is True
    return info.get('app') == app


def screen(backend, app):
    tree = backend.execute('ui.screen', {'app': app})
    if (tree.get('scope') != 'viewport' or not inspection_complete(tree)
            or tree.get('activated_requested_app') or tree.get('tree_status') == 'unavailable'):
        raise QAError('inspection_incomplete', 'A complete viewport of the active app is required')
    return tree['elements']


def matches(node, selector, device):
    if 'identifier' in selector:
        return node.get('identifier', node.get('resource-id')) == selector['identifier']
    keys = ('label',) if device.startswith('ios-sim:') else ('text', 'content-desc')
    return any(node.get(key) == selector['text'] for key in keys)


def landmark_visible(backend, device, app, landmark):
    from .observation import observe
    if 'text' in landmark and device.startswith('ios-sim:'):
        result = backend.native('ui.landmark', dict(landmark, app=app))
        return result.get('visible') is True
    selector = dict(landmark, exact=True)
    tree = backend.execute('ui.screen', dict(selector, app=app))
    obs = observe(tree, selector)
    return (inspection_complete(tree) and not tree.get('activated_requested_app')
            and obs['match_count'] == 1 and obs['visible'] is True)


def recall(backend, options, timings):
    root = scope(options)
    name = named(options, options.name)
    route = read(checked(root, 'routes/' + name + '.json'))
    validate_route(options, route)
    if route['name'] != name or not 100 <= options.timeout_ms <= 30000:
        invalid('Invalid route name or timeout')
    edges = []
    for key in route['edges']:
        edge = read(checked(root, 'edges/' + key + '.json'))
        if hashlib.sha256(json.dumps(edge, sort_keys=True).encode()).hexdigest() != key:
            invalid('Shared navigation edge differs from its reviewed reference')
        edges.append(edge)
    landmarks = validate_chain(edges)
    app, device = options.app, options.device
    result = dict(verified=False, name=name, completed=[], skipped=0, action='not_attempted',
                  expectation=route.get('expectation'), source=route.get('source'))
    result['build'] = app_info(backend, device, app)['build']
    if not active(backend, device, app):
        return dict(result, reason='app_not_active')
    nodes = screen(backend, app)
    positions = []
    for i, landmark in enumerate(landmarks):
        found = [n for n in nodes if matches(n, landmark, device)]
        if len(found) > 1:
            return dict(result, reason='ambiguous_checkpoint', checkpoint=landmark)
        if found:
            positions.append(i)
    if len(positions) != 1:
        return dict(result, reason='unknown_or_ambiguous_screen', matched_checkpoints=positions)
    start = positions[0]
    result.update(skipped=start, last_checkpoint=landmarks[start])
    if start == len(edges):
        # An iOS unfiltered snapshot can establish geometry only. Query the
        # destination directly to obtain positive visibility evidence.
        confirmed = landmark_visible(backend, device, app, landmarks[start])
        return dict(result, verified=confirmed, skipped=start if confirmed else 0,
                    reason='already_at_destination' if confirmed else 'visibility_unknown')
    for i in range(start, len(edges)):
        began = time.monotonic_ns()
        try:
            outcome = execute(backend, device, app, selectors(edges[i]), options.timeout_ms)
        except QAError as error:
            outcome = dict(verified=False, action='unknown', reason=error.code)
        timings.append(('navigation tap', 'completed' if outcome['verified'] else 'unverified',
                        time.monotonic_ns() - began))
        if not outcome['verified']:
            return dict(result, stopped_at=i + 1, action=outcome.get('action', 'unknown'),
                        reason=outcome.get('reason', 'unverified'), observation=outcome)
        result['completed'].append(i + 1)
        result.update(last_checkpoint=landmarks[i + 1], action='tapped')
    return dict(result, verified=True, reason='destination_verified')


def capture(backend, options, run_dir):
    """Record one explicitly identified navigation tap during the actual journey."""
    from collections import Counter
    from .transitions import run_transition

    name = named(options, options.learn)
    app, device = options.app, options.device
    if not app or not options.start_id or options.x is not None or options.y is not None:
        invalid('Learning requires an app, a starting identifier and a semantic navigation target')
    if options.expected_id or options.target_id:
        if not options.expected_id or not options.target_id or options.ref:
            invalid('Supply target-id and expected-id together, or a ref for first-time discovery')
        from argparse import Namespace
        return run_transition(backend, device, Namespace(command='learn-transition', app=app, name=name,
                              start=('identifier', options.start_id), target=('identifier', options.target_id),
                              expected=('identifier', options.expected_id), timeout_ms=5000))
    if not run_dir or not options.ref:
        invalid('Discovery capture requires a run directory and an observed ref')
    if not active(backend, device, app):
        return dict(verified=False, action='not_attempted', reason='app_not_active')
    metadata = app_info(backend, device, app)
    before = screen(backend, app)
    def identifier(node):
        return node.get('identifier') or node.get('resource-id') or ''
    counts = Counter(map(identifier, before))
    targets = [n for n in before if n.get('ref') == options.ref]
    if len(targets) != 1 or counts[options.start_id] != 1:
        return dict(verified=False, action='not_attempted', reason='starting_landmark_or_target_unavailable')
    target = identifier(targets[0])
    if not target or counts[target] != 1:
        return dict(verified=False, action='not_attempted', reason='target_requires_unique_identifier')
    validate_selectors([{'identifier': options.start_id}, {'identifier': target}])
    try:
        backend.execute('ui.tap', {'app': app, 'ref': options.ref})
    except QAError as error:
        return dict(verified=False, action='unknown', reason=error.code)
    try:
        if not active(backend, device, app):
            return dict(verified=False, action='tapped', reason='app_not_active')
        after = Counter(map(identifier, screen(backend, app)))
        candidates = sorted(key for key, count in after.items()
                            if key and len(key) <= 256 and count == 1 and key not in counts)
        if not candidates:
            return dict(verified=False, action='tapped', reason='no_new_unique_landmark')
        receipt = uuid.uuid4().hex
        atomic_json(run_dir / 'navigation-captures' / (receipt + '.json'),
                    dict(schema=1, app=app, device=device, name=name, start=options.start_id, target=target,
                         candidates=candidates, build=metadata['build'], version=metadata['version']))
    except (QAError, OSError) as error:
        return dict(verified=False, action='tapped', reason='capture_incomplete', detail=str(error))
    return dict(verified=False, action='tapped', receipt=receipt, destination_candidates=candidates,
                reason='select_expected_landmark', memory_saved=False)


def confirm(backend, options, run_dir):
    from .observation import observe
    if not run_dir or not re.fullmatch('[0-9a-f]{32}', options.receipt):
        invalid('Use the capture ID and the original run directory')
    record = read(checked(run_dir, 'navigation-captures/' + options.receipt + '.json'))
    if (record.get('device') != options.device or record.get('app') != options.app
            or options.expected_id not in record['candidates']):
        invalid('Capture does not match device, app or observed destination')
    path = path_for(options.device, options.app, record['name'])
    expected = {'identifier': options.expected_id}
    build = app_info(backend, options.device, options.app)
    if build['build'] != record['build'] or not active(backend, options.device, options.app):
        return dict(verified=False, reason='app_or_build_changed', action='not_attempted')
    tree = backend.execute('ui.screen', dict(app=options.app, **expected))
    observation = observe(tree, expected)
    if (not inspection_complete(tree) or tree.get('activated_requested_app')
            or observation['match_count'] != 1 or observation['visible'] is not True):
        return dict(verified=False, reason='destination_unverified', action='not_attempted')
    atomic_json(path, dict(schema=1, start={'identifier': record['start']}, target={'identifier': record['target']},
                           expected=expected, build=record['build'], version=record['version']))
    return dict(verified=True, memory_saved=True, name=record['name'], action='not_attempted')


def save_observed(backend, options, run_dir):
    from .tap_journal import digest
    if not run_dir or not re.fullmatch('[0-9a-f]{32}', options.receipt):
        invalid('Supply the observed tap receipt and its original run')
    record = read(checked(run_dir, 'observed-taps/' + options.receipt + '.json'))
    path = path_for(options.device, options.app, options.name)
    values = [dict([getattr(options, key)]) for key in ('start', 'target', 'expected')]
    validate_selectors(values)
    if record.get('app') != options.app or record.get('device') != options.device:
        invalid('Observed tap belongs to another target')
    for selector, field in zip(values, ('starts', 'targets', 'destinations')):
        if digest(*next(iter(selector.items()))) not in record[field]:
            invalid('Selector does not match the recorded ' + field)
    metadata = app_info(backend, options.device, options.app)
    if not active(backend, options.device, options.app):
        return dict(verified=False, reason='app_not_active')
    if not landmark_visible(backend, options.device, options.app, values[2]):
        return dict(verified=False, reason='destination_visibility_unverified')
    atomic_json(path, dict(zip(('start', 'target', 'expected'), values),
                          schema=1, version=metadata['version'], build=metadata['build']))
    return dict(verified=True, memory_saved=True, name=options.name, action='not_attempted')
