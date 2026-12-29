"""Build and select the XCTest helper locally. Does not contact a simulator."""
from pathlib import Path
import argparse
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'toolkit'))
from app_pilot.devices import build_ios_helper

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--iphone', help='Authorized physical UDID for signed device build')
    parser.add_argument('--team', help='Personal development team for Xcode signing')
    parser.set_defaults(output_dir=None)
    print(build_ios_helper(parser.parse_args())['xctestrun'])
