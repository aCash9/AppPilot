"""Host-local generated files stay outside the portable skill source."""
import os
from pathlib import Path
import re
import uuid
from datetime import datetime


def workspace_root():
    return Path.home() / 'Documents' / 'app-pilot'


def runtime_root():
    override = os.environ.get('APP_PILOT_HOME')
    if override:
        return Path(override).expanduser().absolute()
    return workspace_root() / '_runtime'


def start_run(app_name):
    name = app_name.strip()
    if not re.fullmatch(r'[\w][\w .-]{0,99}', name) or name.casefold() == '_runtime' or name.endswith('.'):
        raise ValueError('Use a short app display name without path separators or a reserved directory name')
    root = workspace_root()
    parent = root / name / 'runs'
    if parent.resolve() != root.resolve() / name / 'runs':
        raise ValueError('App run directory cannot redirect outside its expected location')
    run = parent / (datetime.now().strftime('%Y-%m-%d_%H-%M-%S') + '-' + uuid.uuid4().hex[:8])
    run.mkdir(mode=0o700, parents=True)
    evidence = run / 'evidence'
    evidence.mkdir(mode=0o700)
    return dict(directory=str(run), steps=str(run / 'steps.json'), report=str(run / 'report.md'), metrics=str(run / 'developer-metrics.md'), evidence=str(evidence))


def state_root():
    return Path(os.environ['APP_PILOT_STATE_DIR']).expanduser().absolute() if os.environ.get('APP_PILOT_STATE_DIR') else runtime_root() / 'state'
