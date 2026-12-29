"""Export a private navigation snapshot without starting a device session."""
import argparse
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'toolkit'))
from app_pilot.app_map import export_map
from app_pilot.paths import state_root

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', help='Exact application package or bundle ID')
    args = parser.parse_args()
    try:
        print(export_map(state_root(), args.app))
    except (ValueError, OSError) as error:
        parser.exit(1, f'App Map unavailable: {error}\n')
