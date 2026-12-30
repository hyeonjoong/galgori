import json
import sys

import pytest

from galgori.cli import main


@pytest.fixture
def script(tmp_path):
    """Writes a Python hook and returns its handler. Exec form, so the path needs no quotes on any system."""
    project = tmp_path / "work"
    (project / ".claude" / "hooks").mkdir(parents=True)

    def write(body, **extra):
        path = project / ".claude" / "hooks" / f"hook{len(list(project.rglob('*.py')))}.py"
        path.write_text("import json, sys, os, time\n" + body, encoding="utf-8")
        return {"type": "command", "command": sys.executable, "args": ["${CLAUDE_PROJECT_DIR}/.claude/hooks/" + path.name], **extra}

    write.project = project
    return write


@pytest.fixture
def galgori(tmp_path, capsys):
    """Runs the command line on made-up settings. Returns exit code and parsed JSON."""

    def call(action, hooks, *options, project=None):
        file = tmp_path / "settings.json"
        file.write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
        code = main([action, "--settings", str(file), "--project", str(project or tmp_path), "--json", *options])
        return code, json.loads(capsys.readouterr().out)

    return call
