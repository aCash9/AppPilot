"""Local measurements for completed CLI invocations in a QA run."""
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid

from .core import QAError, atomic_json, write_artifact


def record(directory, options, instant, duration, outcome, timings):
    # One atomic file per invocation permits concurrent CLI processes.
    event = dict(start_ns=instant, duration_ns=duration, command=getattr(options, 'operation', options.command),
                 step=options.step, outcome=outcome, batch_steps=timings)
    if hasattr(options, 'navigation_metrics'):
        event['navigation'] = options.navigation_metrics
    atomic_json(directory / '.command-timings' / (uuid.uuid4().hex + '.json'), event)


def seconds(ns):
    return f'{ns / 1_000_000_000:,.3f} s'


def navigation_summary(events):
    nav = [e.get('navigation', {}) for e in events]
    counts = {key: sum(n.get(key, 0) for n in nav) for key in (
        'learned_taps', 'shared_routes', 'verified_taps', 'skipped_taps', 'review_navigation', 'uncaptured')}
    if counts['shared_routes']:
        status = 'Route exported to the project catalog for review.'
    elif counts['verified_taps'] or counts['skipped_taps']:
        status = 'Shared navigation used.'
    elif counts['learned_taps']:
        status = 'Local taps learned. No team route export recorded.'
    elif counts['review_navigation']:
        status = 'Tap candidates observed. No reviewed navigation saved.'
    elif any(e['command'] in ('ui.tap', 'tap') for e in events):
        status = 'Taps recorded without a verified reusable navigation step.'
    else:
        status = 'No eligible navigation recorded.'
    return dict(counts, status=status)


def events_for(directory):
    return sorted((json.loads(p.read_text()) for p in (directory / '.command-timings').glob('*.json')),
                  key=lambda e: e['start_ns'])


def render(directory, output=None):
    directory = Path(directory).expanduser().resolve()
    if not (directory / 'evidence').is_dir():
        raise QAError('invalid_argument', 'Use the directory returned by start-run')
    events = events_for(directory)
    lines = ['# Developer metrics', '', '## Execution summary', '']
    if not events:
        lines.append('No command timings were recorded for this run.')
    else:
        total = sum(e['duration_ns'] for e in events)
        longest = max(events, key=lambda e: e['duration_ns'])
        lines += [f"Recorded {len(events)} device commands. Summed command time was **{seconds(total)}**.",
                  f"The longest command was **{longest['command']}** at **{seconds(longest['duration_ns'])}**.",
                  '', '## Time by QA step', '', '| Observation in steps.json | Commands | Summed time |',
                  '| --- | ---: | ---: |']
        groups = defaultdict(list)
        for event in events:
            groups[event['step']].append(event['duration_ns'])
        for step, durations in groups.items():
            lines.append(f"| {step or 'Unassigned'} | {len(durations)} | {seconds(sum(durations))} |")
        summary = navigation_summary(events)
        lines += ['', '## Navigation memory', '', summary['status'], '',
                  f"Learned {summary['learned_taps']} taps locally. Recorded {summary['shared_routes']} route exports. "
                  f"Reused {summary['verified_taps']} verified taps and skipped {summary['skipped_taps']} prefix taps. "
                  f"Recorded {summary['review_navigation']} review candidates."]
        lines += ['', '## Command timeline', '', '| Start (UTC) | QA step | Operation | Command outcome | Duration |',
                  '| --- | ---: | --- | --- | ---: |']
        for event in events:
            when = datetime.fromtimestamp(event['start_ns'] / 1e9, timezone.utc).isoformat(timespec='milliseconds')
            step = event['step'] or '—'
            lines.append(f"| {when} | {step} | {event['command']} | {event['outcome']} | {seconds(event['duration_ns'])} |")
            for index, (op, outcome, duration) in enumerate(event['batch_steps'], 1):
                label = 'Route tap' if event['command'] == 'recall-route' else 'Batch item'
                lines.append(f"| ↳ | {step} | {label} {index} · {op} | {outcome} | {seconds(duration)} |")
    lines += ['', 'Durations cover CLI handling and device waits. Batch items include their requested delays and '
              'are included in the parent duration. Concurrent commands can overlap. Time between commands, '
              'agent reasoning and external tools is unmeasured. Feature verdicts appear in the QA report.', '']
    return {'path': write_artifact(output or directory / 'developer-metrics.md', '\n'.join(lines).encode()),
            'commands': len(events)}
