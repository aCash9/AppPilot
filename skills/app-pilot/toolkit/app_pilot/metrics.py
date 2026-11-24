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
    atomic_json(directory / '.command-timings' / (uuid.uuid4().hex + '.json'), event)


def seconds(ns):
    return f'{ns / 1_000_000_000:,.3f} s'


def render(directory, output=None):
    directory = Path(directory).expanduser().resolve()
    if not (directory / 'evidence').is_dir():
        raise QAError('invalid_argument', 'Use the directory returned by start-run')
    events = sorted((json.loads(p.read_text()) for p in (directory / '.command-timings').glob('*.json')),
                    key=lambda e: e['start_ns'])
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
        lines += ['', '## Command timeline', '', '| Start (UTC) | QA step | Operation | Command outcome | Duration |',
                  '| --- | ---: | --- | --- | ---: |']
        for event in events:
            when = datetime.fromtimestamp(event['start_ns'] / 1e9, timezone.utc).isoformat(timespec='milliseconds')
            step = event['step'] or '—'
            lines.append(f"| {when} | {step} | {event['command']} | {event['outcome']} | {seconds(event['duration_ns'])} |")
            for index, (op, outcome, duration) in enumerate(event['batch_steps'], 1):
                lines.append(f"| ↳ | {step} | Batch item {index} · {op} | {outcome} | {seconds(duration)} |")
    lines += ['', 'Durations cover CLI handling and device waits. Batch items include their requested delays and '
              'are included in the parent duration. Concurrent commands can overlap. Time between commands, '
              'agent reasoning and external tools is unmeasured. Feature verdicts appear in the QA report.', '']
    return {'path': write_artifact(output or directory / 'developer-metrics.md', '\n'.join(lines).encode()),
            'commands': len(events)}
