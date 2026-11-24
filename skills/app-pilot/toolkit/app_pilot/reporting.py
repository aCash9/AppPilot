"""Render recorded observations, without inventing verdicts or evidence."""
from datetime import datetime
import json
import html
import os
from pathlib import Path
from urllib.parse import quote
from .core import QAError, write_artifact


def _cell(value):
    return html.escape(str(value) if value is not None else '', quote=False).replace('\\', '\\\\').replace('|', '\\|').replace('\r', '').replace('\n', '<br>')


def generate_report(steps_file, output, feature):
    steps_file, output = Path(steps_file).expanduser().resolve(), Path(output).expanduser().absolute()
    if steps_file.stat().st_size > 2 * 1024 * 1024:
        raise QAError('invalid_report', 'Recorded steps exceed 2 MiB')
    data = json.loads(steps_file.read_text())
    steps = data.get('steps') if isinstance(data, dict) else data
    if not isinstance(steps, list) or len(steps) > 500:
        raise QAError('invalid_report', 'Provide a JSON array of at most 500 observations, or a batch result with steps')
    rows = []
    screenshots = {}
    counts = dict.fromkeys(('passed', 'failed', 'blocked', 'not-run', 'executed'), 0)
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            raise QAError('invalid_report', 'Each observation must be a JSON object')
        status = step.get('status', 'executed')
        if status not in counts:
            raise QAError('invalid_report', 'Unknown observation status: ' + str(status))
        if step.get('ok') is False and 'status' not in step:
            status = 'blocked'  # Tool failure alone is not an app defect.
        counts[status] += 1
        links = []
        evidence = step.get('evidence', [])
        if not isinstance(evidence, list) or any(not isinstance(item, str) for item in evidence):
            raise QAError('invalid_report', 'evidence must be an array of file paths')
        for item in evidence:
            path = Path(item).expanduser()
            if not path.is_absolute():
                path = steps_file.parent / path
            if not path.is_file():
                raise QAError('evidence_missing', 'Recorded evidence does not exist: ' + str(path))
            target = quote(os.path.relpath(path.resolve(), output.parent.resolve()), safe='/.-_')
            label = _cell(path.name).replace('[', '\\[').replace(']', '\\]')
            links.append('[' + label + '](' + target + ')')
            if path.suffix.lower() in ('.png', '.jpg', '.jpeg'):
                screenshots.setdefault(target, label)
        rows.append(f'| {index + 1} | ' + ' | '.join([_cell(step.get('name', step.get('operation', 'Step ' + str(index + 1)))),
                                        status, _cell(step.get('expected', '')), _cell(step.get('actual', '')),
                                        ', '.join(links)]) + ' |')
    text = '# QA report · ' + _cell(feature) + '\n\nPrepared ' + datetime.now().astimezone().isoformat(timespec='seconds')
    text += '\n\n## Results at a glance\n\n'
    text += '| Passed | Failed | Blocked | Not run | Executed only |\n| ---: | ---: | ---: | ---: | ---: |\n'
    text += '| ' + ' | '.join(map(str, counts.values())) + ' |'
    if not steps:
        text += '\n\nNo observations were recorded.'
    metadata = data if isinstance(data, dict) else {}
    cleanup = metadata.get('cleanup_authorized', False)
    if not isinstance(cleanup, bool):
        raise QAError('invalid_report', 'cleanup_authorized must be true or false')
    environment = metadata.get('environment', {})
    if not isinstance(environment, dict):
        raise QAError('invalid_report', 'environment must be an object')
    for title, key in [('Findings', 'findings'), ('Limitations', 'limitations'), ('Test data left behind', 'test_data_left_behind')]:
        values = metadata.get(key, [])
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise QAError('invalid_report', key + ' must be an array of strings')
    def section(title, values):
        body = '\n'.join('- ' + _cell(value) for value in values) or 'None recorded.'
        return '\n\n## ' + title + '\n\n' + body
    text += section('Findings', metadata.get('findings', []))
    text += section('Limitations', metadata.get('limitations', []))
    text += '\n\n## Coverage\n\n| Step | Journey / check | Status | Expected | Observed | Evidence |\n| ---: | --- | --- | --- | --- | --- |\n'
    text += '\n'.join(rows)
    if screenshots:
        text += '\n\n## Screenshots\n\n'
        text += '\n\n'.join('![' + label + '](' + target + ')' for target, label in screenshots.items())
    text += '\n\n## Environment\n\n'
    text += '\n'.join('- ' + _cell(key) + ': ' + _cell(value) for key, value in environment.items()) or 'Not recorded.'
    text += section('Test data left behind', metadata.get('test_data_left_behind', []))
    text += '\n\nCleanup authorized: ' + str(cleanup).lower() + '. This field records authorization; report generation deletes nothing.\n'
    text += '\nExecuted means a tool ran, not that a feature passed. Current-screen visibility, local relaunch persistence, cloud persistence and cross-device sync require separate evidence.\n'
    return {'path': write_artifact(output, text.encode()), 'observations': len(rows),
            'note': 'Report rendered from recorded observations and metadata; no findings or verification inferred'}
