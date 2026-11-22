"""Host-local generated files stay outside the portable skill source."""
import os
from pathlib import Path
import sys


def runtime_root():
    override = os.environ.get('APP_PILOT_HOME')
    if override:
        return Path(override).expanduser().absolute()
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Caches/app-pilot'
    if os.name == 'nt':
        return Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'app-pilot'
    return Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache'))) / 'app-pilot'


def state_root():
    return Path(os.environ['APP_PILOT_STATE_DIR']).expanduser().absolute() if os.environ.get('APP_PILOT_STATE_DIR') else runtime_root() / 'state'
