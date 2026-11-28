"""Verified single-tap navigation and reusable app-local selectors."""
import json
import re
import time

from .core import QAError, atomic_json
from .metadata import app_info
from .paths import state_root


def path_for(device, app, name):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,254}', app):
        raise QAError('invalid_argument', 'Provide the app package or bundle identifier')
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', name):
        raise QAError('invalid_argument', 'Use a short lowercase transition name')
    return state_root() / 'transitions' / device.split(':', 1)[0] / app / (name + '.json')


def list_transitions(device, app):
    directory = path_for(device, app, 'unused').parent
    return {'transitions': sorted(path.stem for path in directory.glob('*.json'))}


def validate_selectors(selectors):
    for selector in selectors:
        if (not isinstance(selector, dict) or len(selector) != 1
                or next(iter(selector)) not in ('identifier', 'text')
                or any(not isinstance(v, str) or not v.strip() or len(v) > 256 for v in selector.values())):
            raise QAError('invalid_argument', 'Each landmark needs one exact identifier or static text label')


def execute(backend, device, app, selectors, timeout_ms):
    validate_selectors(selectors)
    start, target, expected = selectors
    if device.startswith('android:'):
        result = backend.transition(app, start, target, expected, timeout_ms)
    else:
        args = {'app': app, 'timeout_ms': timeout_ms}
        for label, selector in zip(('start', 'target', 'expected'), selectors):
            key, value = next(iter(selector.items()))
            args[label + '_' + key] = value
        result = backend.native('ui.transition', args)
    if not isinstance(result, dict) or type(result.get('verified')) is not bool:
        raise QAError('driver_error', 'Invalid transition result. Inspect the device before repeating any action.')
    if result['verified'] and result.get('action') != 'tapped':
        raise QAError('driver_error', 'Verified transition result lacks a tap outcome')
    return result


def run_transition(backend, device, options):
    began = time.monotonic()
    path = path_for(device, options.app, options.name)
    if not 100 <= options.timeout_ms <= 30000:
        raise QAError('invalid_argument', 'Transition timeout must be 100..30000 ms')
    if options.command == 'recall-transition':
        try:
            record = json.loads(path.read_text())
        except FileNotFoundError as error:
            raise QAError('transition_missing', 'No verified transition is stored under that name') from error
        if not isinstance(record, dict) or record.get('schema') != 1:
            raise QAError('invalid_request', 'Unsupported stored transition format')
        selectors = [record.get(key) for key in ('start', 'target', 'expected')]
    else:
        selectors = [getattr(options, key) for key in ('start', 'target', 'expected')]
        selectors = [dict([item]) for item in selectors]
    metadata = app_info(backend, device, options.app)
    result = execute(backend, device, options.app, selectors, options.timeout_ms)
    result.update(name=options.name, build=metadata['build'], memory_saved=False)
    if result['verified']:
        record = dict(zip(('start', 'target', 'expected'), selectors),
                      schema=1, version=metadata['version'], build=metadata['build'])
        try:
            atomic_json(path, record)
        except OSError as error:
            result['memory_error'] = str(error)
        else:
            result['memory_saved'] = True
    return dict(result, elapsed_ms=round((time.monotonic() - began) * 1000))
