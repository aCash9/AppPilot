#!/usr/bin/env python3
"""Run the bundled independent AppPilot tools."""
from pathlib import Path
import sys
sys.dont_write_bytecode = True
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'toolkit'))
from app_pilot.archive.cli import main
if __name__ == '__main__':
    raise SystemExit(main())
