"""Bound iOS viewport reads and collect independent visual evidence on a timeout."""
from datetime import datetime, timezone
import math
from pathlib import Path
import struct
import time
import uuid

from .core import QAError, process_deadline
from .paths import runtime_root


def read_viewport(backend, device, arguments, read, timeout, semantic_budget, query=False):
    for value, name in ((timeout, 'timeout'), (semantic_budget, 'semantic-budget')):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0 < value <= 300):
            raise QAError('invalid_argument', name + ' must be greater than zero and at most 300 seconds')
    # Give a cold XCTest launch most of the deadline; reserve one third for
    # simctl. Once the helper session is warm, honor the shorter readiness
    # budget so a stalled semantic read falls back promptly.
    readiness = getattr(backend, 'session_ready', None)
    try:
        warm = bool(readiness()) if callable(readiness) else False
    except Exception:
        warm = False
    budget = min(semantic_budget if warm else max(semantic_budget, timeout * 2 / 3),
                 timeout * 2 / 3)
    started = time.monotonic()
    with process_deadline(timeout):
        try:
            with process_deadline(budget):
                result = read()
            return dict(result, semantic_read={'status': 'completed'})
        except QAError as error:
            if error.code not in ('timeout', 'inspection_timeout'):
                raise
            semantic = {'status': 'timed_out', 'budget_seconds': budget,
                        'elapsed_ms': round((time.monotonic() - started) * 1000),
                        'error': error.as_dict()}

        run_dir = getattr(backend, 'session_dir', None)
        directory = (Path(run_dir) if run_dir else runtime_root()) / 'evidence'
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = (directory / ('viewport-' + uuid.uuid4().hex + '.png')).absolute()
        try:
            capture = backend.execute('screen.screenshot', {'path': str(path)})
            if not isinstance(capture, dict) or capture.get('path') != str(path):
                raise QAError('invalid_artifact', 'Simulator capture did not return the requested evidence path')
            with path.open('rb') as image:
                header = image.read(24)
            if len(header) != 24 or header[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR':
                raise QAError('invalid_artifact', 'Simulator screenshot has no PNG dimensions')
            width, height = struct.unpack('>II', header[16:])
            if not width or not height:
                raise QAError('invalid_artifact', 'Simulator screenshot dimensions must be positive')
        except (OSError, QAError) as error:
            cause = error.as_dict() if isinstance(error, QAError) else {'message': str(error)}
            raise QAError('visual_fallback_failed', 'Semantic inspection timed out and simulator capture failed',
                          {'semantic_read': semantic, 'screenshot_error': cause}) from error
    screenshot = {'path': str(path), 'width': width, 'height': height, 'units': 'pixels',
                  'captured_at': datetime.now(timezone.utc).isoformat(), 'device': device,
                  'scope': 'selected simulator display', 'source': 'simctl io screenshot'}
    result = {'semantic_read': semantic, 'tree_status': 'unavailable', 'inspection_complete': False,
              'scope': 'viewport', 'requested_app': arguments.get('app'), 'screenshot': screenshot,
              'next_step': 'Inspect the screenshot. App identity, element visibility and absence remain unverified.'}
    if query:
        result.update(match_count=None, visible=None, absence_confirmed=False,
                      selector={key: value for key, value in arguments.items() if key != 'app'})
    return result
