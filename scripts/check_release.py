#!/usr/bin/env python3
"""Dependency-free package check and isolated installed-folder smoke test."""
import ast
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'skills/app-pilot'


def check():
    assert (SKILL / 'LICENSE').read_bytes() == (ROOT / 'LICENSE').read_bytes(), 'Skill license differs from repository license'
    text = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
    header, body = text.split('---', 2)[1:]
    fields = dict(line.split(': ', 1) for line in header.strip().splitlines())
    assert fields['name'] == SKILL.name, 'Skill name must match its directory'
    assert re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', fields['name'])
    assert 0 < len(fields['description']) <= 1024
    assert len(fields.get('compatibility', '')) <= 500
    # This repository intentionally uses plain scalar frontmatter. This check
    # does not claim to validate arbitrary YAML from other repositories.
    assert set(fields) <= {'name', 'description', 'compatibility', 'license'}
    assert len(body.splitlines()) <= 100, 'Keep the entrypoint focused'
    allowed = {'.py', '.md', '.java', '.swift', '.xml', '.plist', '.txt', '.html'}
    files = []
    for path in SKILL.rglob('*'):
        if '__pycache__' in path.parts:
            continue
        assert not path.is_symlink(), 'Skill must not depend on symlinks: ' + str(path)
        if not path.is_file():
            continue
        assert path == SKILL / 'LICENSE' or path.suffix in allowed, 'Unexpected distributable file: ' + str(path)
        assert not any(part.startswith('.') for part in path.relative_to(SKILL).parts), 'Generated/private files in skill'
        assert path.stat().st_size < 1024 * 1024, 'Unexpectedly large source file'
        content = path.read_text(encoding='utf-8')
        assert '/Users/' not in content and '/home/' not in content, 'Personal host path in distributable source'
        if path.suffix == '.py':
            ast.parse(content, filename=str(path), feature_version=(3, 9))
        if path.suffix == '.md':
            for target in re.findall(r'\]\(([^)]+)\)', content):
                if '://' not in target and not target.startswith('#'):
                    assert (path.parent / target.split('#')[0]).is_file(), 'Broken reference: ' + target
        files.append(path)
    with tempfile.TemporaryDirectory(prefix='app-pilot-package-') as temporary:
        installed = Path(temporary)/'installed/app-pilot'
        for source in files:
            destination = installed/source.relative_to(SKILL)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        pilot = [sys.executable, str(installed/'scripts/pilot.py')]
        smoke = subprocess.run(pilot, input='["finish"]\n', cwd=temporary,
                               capture_output=True, text=True, timeout=10)
        assert smoke.returncode == 0, smoke.stderr
        command = [sys.executable, str(installed/'archive/scripts/app_pilot.py')]
        for args in (['--version'], ['--help'], ['doctor'], ['capabilities']):
            result = subprocess.run(command + args, cwd=temporary, capture_output=True, text=True, timeout=20)
            assert result.returncode == 0, result.stderr + result.stdout
            if args[0] in ('doctor', 'capabilities'):
                assert json.loads(result.stdout)['ok'] is True
    print('Release package checks passed: %s source files; isolated visual and archived CLI smoke passed' % len(files))


if __name__ == '__main__':
    check()
