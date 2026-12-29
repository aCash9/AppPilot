#!/usr/bin/env python3
"""Keep one agent connection open. Each request and response is a single JSON line."""
import json
import os
import signal
import time
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'toolkit'))
from app_pilot.devices import discover, get_backend
from app_pilot.visual import Session, require
from app_pilot.core import QAError


def respond(**value):
    print(json.dumps(value, ensure_ascii=False, separators=(',', ':')), flush=True)


class SessionEnded(KeyboardInterrupt):
    pass


def end_session(signum, frame):
    raise SessionEnded('Idle timeout' if signum == signal.SIGALRM else 'Terminal disconnected')


def requests(current):
    while True:
        # Arm the lease only while waiting for input, never mid-gesture.
        start = time.monotonic()
        signal.alarm(180)
        try:
            line = sys.stdin.readline()
        finally:
            signal.alarm(0)
            session = current()
            if session:
                session.idle_seconds += time.monotonic()-start
        if not line:
            return
        yield line


HOST_HINT = ('Launch python3 -B skills/app-pilot/scripts/pilot.py --ios with host access '
             '(Codex sandbox_permissions=require_escalated, tty=true). Keep stdin open.')


def main(sandboxed=False):
    if sandboxed and '--ios' in sys.argv:
        respond(ok=False, code='ios_host_required', error='Xcode services require host access. No discovery attempted.',
                next=HOST_HINT)
        return 1
    session = None
    inventory = set()
    failed = False
    handlers = {sig: signal.signal(sig, end_session) for sig in (signal.SIGALRM, signal.SIGHUP, signal.SIGTERM)}
    try:
        for line in requests(lambda: session):
            request = None
            try:
                require(len(line) <= 65536, 'Request too large')
                request = json.loads(line)
                require(isinstance(request, list) and request, 'Send one JSON array')
                op, *args = request
                if op == 'finish':
                    break
                if session is None:
                    if op == 'devices':
                        inventory.clear()
                        platform = args[0] if args else 'all'
                        require(platform in ('ios', 'android', 'all', 'iphone', 'android-phone'), 'Choose ios, android, android-phone, all or iphone')
                        if sandboxed and platform in ('ios','iphone'):
                            raise QAError('ios_host_required', 'Xcode services require host access. No discovery attempted.')
                        if platform == 'iphone':
                            from app_pilot.iphone import discover as phones
                            result = dict(devices=phones(), errors=[])
                        else:
                            if sandboxed and platform == 'all':
                                result = discover('android')
                                result['errors'].append(dict(platform='ios', code='ios_host_required', message=HOST_HINT))
                            else:
                                result = discover(platform)
                        if not result['devices'] and not result['errors']:
                            result['next'] = {'android-phone':'Unlock and authorize the phone. Check adb devices -l for a unique serial, device state and usb: path.',
                                              'ios':'No booted simulator. Ask the developer to boot the target.',
                                              'iphone':'No eligible paired wired iPhone. Check USB and unlock the device.'}.get(
                                                  platform, 'No eligible running target. Check the requested device.')
                        inventory = {item['id'] for item in result['devices']}
                        require(inventory or not result['errors'], str(result['errors']))
                    else:
                        require(op == 'start', 'Discover devices and start a run first')
                        require(len(args) in (3, 4), 'Supply device, app, feature and optionally zoom profile')
                        device, app, feature, *zoom = args
                        require(device in inventory, 'Select an exact running ID from devices')
                        require(all(isinstance(v, str) and v.strip() for v in (app, feature)), 'Supply app and feature')
                        if device.startswith('iphone:'):
                            from app_pilot.iphone import Phone
                            backend = Phone(device.split(':',1)[1], app)
                        elif platform == 'android-phone':
                            backend = get_backend(device, android_phone=True)
                        else:
                            backend = get_backend(device)
                        session = Session(backend, device, app, feature, *zoom)
                        result = session.open()
                else:
                    require(session.frame is not None, 'Startup failed. Finish and resolve setup first')
                    result = session.handle(request)
                respond(ok=True, result=result)
            except (ValueError, OSError, QAError, TypeError, KeyError, RuntimeError) as error:
                message = str(error) if isinstance(error, (ValueError, QAError, OSError)) else 'Invalid request or missing mapping'
                recoverable = (session and session.ready and sys.stdin.isatty()
                               and isinstance(error, (ValueError, TypeError, KeyError)))
                failed = failed or not recoverable
                code = error.code if isinstance(error, QAError) else 'invalid_request'
                next_step = 'Inspect the returned image and correct the request. Do not repeat an input.'
                if code == 'ios_host_required':
                    next_step = HOST_HINT
                elif session is None and isinstance(request, list) and request[:1] == ['devices'] and request[1:2] in (['iphone'], ['ios']):
                    platform = request[1]
                    code = platform+'_discovery_failed'
                    tool = 'devicectl' if platform == 'iphone' else 'simctl'
                    details = error.details if isinstance(error, QAError) else None
                    diagnostic = (details or {}).get('stderr', '')[-600:]
                    message = f'Xcode {tool} discovery failed ({message}). Connection status unknown. {diagnostic}'.strip()
                    next_step = HOST_HINT + f' Send ["devices","{platform}"] again. If host discovery fails, report the error.'
                progress = session.flow_progress if session else None
                if session:
                    if session.uncertain:
                        next_step = 'Outcome unknown. Use ["see"] before input. Never retry automatically.'
                    if code in ('phone_transport','runner_closed','runner_exited'):
                        next_step = 'Finish and inspect in a fresh session. Never repeat an uncertain input.'
                    if not session.frame:
                        next_step = {
                            'app_not_active': 'Device found. Open the selected app and start a fresh session.',
                            'device_locked': 'Device found. Unlock it and open the requested app before a fresh session.',
                            'device_busy': 'Wait for the owning runner to finish or expire. Never remove its lock.'
                        }.get(code, 'Finish and resolve startup before a new run.')
                    if progress and progress.get('journey'):
                        session.record('Paused at step '+str(progress['number']), actual=message,
                                       expected=progress['expected'], flow=progress)
                    else:
                        session.record('Request rejected' if recoverable else 'Stopped',
                                       'executed' if recoverable and not progress else 'blocked', message, flow=progress)
                if progress:
                    session.flow_progress = None
                    if progress.get('journey'):
                        next_step = ('Inspect the stop and last verified checkpoint. Never repeat a dispatched step. '
                                     'Resolve the blocker, then send '+json.dumps(['resume',progress['journey']]))
                    else:
                        next_step = 'Inspect the stopped step. Do not restart the entire flow or repeat uncertain input.'
                respond(ok=False, progress=progress, code=code, error=message,
                        image=str(session.frame.path) if session and session.frame else None,
                        next=next_step, run=str(session.run) if session else None)
                if not sys.stdin.isatty() or (session and not session.frame):
                    break
    except (KeyboardInterrupt, BrokenPipeError) as error:
        failed = True
        if session:
            session.record('Interrupted', 'blocked', str(error) or 'Session interrupted')
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        if session:
            paths = session.finish()
            failed = failed or any(e['status'] in ('failed', 'blocked') for e in session.events)
            respond(ok=not failed, **paths)
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main(os.environ.get('CODEX_SANDBOX') == 'seatbelt'))
