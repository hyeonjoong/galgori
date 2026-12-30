"""Real runs of invented hooks with known faults."""

import json
import os
import sys

import pytest

from galgori.cli import main

READ = "event = json.loads(sys.stdin.buffer.read().decode('utf-8') or '{}')\n"


def one(galgori, script, event, handler, *options, matcher=None):
    group = {"hooks": [handler], **({} if matcher is None else {"matcher": matcher})}
    code, result = galgori("try", {event: [group]}, "--yes-run", "--repeat", "1", *options, project=script.project)
    hook = result["hooks"][0]
    return code, hook["run"], {f["code"]: f for f in hook["findings"]}


def test_good_hook_has_no_findings(galgori, script):
    body = READ + "if 'git push' in event.get('tool_input', {}).get('command', ''):\n    sys.exit('no')\n"
    handler = script("try:\n" + "".join("    " + line + "\n" for line in body.splitlines()) + "except ValueError:\n    print('unreadable', file=sys.stderr); sys.exit(2)\n")
    code, ran, found = one(galgori, script, "PreToolUse", handler, matcher="Bash")
    assert (code, found) == (0, {})
    assert ran["runs"] == 13
    assert {k for k, v in ran["effects"].items() if v == "block"} == {"input cut off"}
    assert ran["effects"]["planted files"] == "not run"


def test_stop_loop_and_its_repair(galgori, script):
    block = "print(json.dumps({'decision': 'block', 'reason': 'go on'}))\n"
    code, ran, found = one(galgori, script, "Stop", script(block))
    assert code == 1
    assert "after 8 rounds in a row" in found["stop-loop"]["message"]
    fixed = script("try:\n    " + READ + "except ValueError:\n    event = {}\nif event.get('stop_hook_active') is False:\n    " + block)
    code, ran, found = one(galgori, script, "Stop", fixed)
    assert (code, found, ran["effects"]["ordinary"], ran["effects"]["stop_hook_active"]) == (0, {}, "block", "nothing")


def test_korean_input_failure_is_named(galgori, script):
    code, ran, found = one(galgori, script, "UserPromptSubmit", script("sys.stdin.buffer.read().decode('ascii')\n"))
    assert code == 1
    assert found["exit-other"]["inputs"] == ["korean and emoji"]
    assert "UnicodeDecodeError" in found["exit-other"]["message"]
    assert ran["effects"]["ordinary"] == "nothing"


def test_missing_field_crash_is_a_note(galgori, script):
    code, _, found = one(galgori, script, "PreToolUse", script("raw = sys.stdin.buffer.read().decode('utf-8')\nif raw.endswith('}'):\n    json.loads(raw)['tool_input']['command']\n"), matcher="Bash")
    assert code == 0
    assert (found["exit-other"]["level"], found["exit-other"]["inputs"]) == ("note", ["missing fields"])
    assert "KeyError: 'tool_input'" in found["exit-other"]["message"]


@pytest.mark.parametrize(
    ("body", "needed"),
    [
        ("open('config/policy.json')\n", "config/policy.json"),
        ("sys.path.insert(0, os.getcwd())\nimport tools.rules\n", "tools"),
        ("print('config/policy.json is not found', file=sys.stderr); sys.exit(2)\n", "config/policy.json"),
        ("sys.exit(0 if os.path.exists('config/policy.json') else 1)\n", "config/policy.json"),
        ("sys.exit('fatal: not a git repository')\n", ".git"),
    ],
)
def test_hook_that_needs_other_project_files_is_not_called_broken(galgori, script, body, needed):
    for file in ("config/policy.json", "tools/rules.py", ".git/HEAD"):
        (script.project / file).parent.mkdir(exist_ok=True)
        (script.project / file).write_text("{}", encoding="utf-8")
    code, ran, found = one(galgori, script, "PreToolUse", script(body), matcher="Bash")
    assert (code, ran["effects"], list(found)) == (0, {"ordinary": "cannot tell"}, ["needs-project-files"])
    assert f"does not copy: {needed}." in found["needs-project-files"]["message"]


def test_fault_is_shown_when_the_script_only_mentions_a_project_folder(galgori, script):
    """The words of the script count only when the hook failed without a word on stdout or stderr."""
    (script.project / "src").mkdir()
    code, ran, found = one(galgori, script, "PreToolUse", script("print('Blocked: src is frozen'); sys.exit(2)\n"), matcher="Bash")
    assert (code, ran["effects"]["ordinary"], list(found)) == (0, "block", ["block-silent"])
    answer = "{'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny'}}"
    code, ran, found = one(galgori, script, "PreToolUse", script(f"print('checking src'); print(json.dumps({answer}))\n"), matcher="Bash")
    assert (code, ran["effects"]["ordinary"], found["output-mixed"]["level"]) == (1, "fail", "error")


def test_one_fault_is_counted_once(galgori, script):
    handler = script("print(json.dumps({'permissionDecision': 'deny'}))\n")
    _, result = galgori("try", {"PreToolUse": [{"matcher": "Bash", "hooks": [handler]}]}, "--yes-run", "--repeat", "1", project=script.project)
    assert result["counts"] == {"error": 1, "warn": 0, "note": 0}
    assert result["hooks"][0]["findings"][0]["inputs"] == ["ordinary", "korean and emoji", "very long text", "unknown fields"]


def test_file_that_is_missing_everywhere_is_an_error(galgori, script):
    code, ran, found = one(galgori, script, "PreToolUse", script("open('config/policy.json')\n"), matcher="Bash")
    assert (code, ran["effects"]["ordinary"], found["exit-other"]["level"]) == (1, "fail", "error")


def test_reminder_once_per_session_is_not_a_quoting_fault(galgori, script, tmp_path):
    mark = str(tmp_path / "reminded")
    code, _, found = one(galgori, script, "UserPromptSubmit", script(f"if not os.path.exists({mark!r}):\n    open({mark!r}, 'w').close()\n    print('Remember the tests.')\n"))
    assert code == 0
    assert "space-in-path" not in found
    assert "remember earlier runs" in found["answer-once"]["message"]


def test_warning_and_hint_when_hooks_are_run(script, capsys):
    guard = script("command = json.loads(sys.stdin.read() or '{}').get('tool_input', {}).get('command', '')\nif 'rm -rf' in command:\n    sys.exit(1)\n")
    file = script.project / "s.json"
    file.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [guard]}]}}), encoding="utf-8")
    base = ["--settings", str(file), "--project", str(script.project), "--yes-run"]
    assert main(["try", *base, "--repeat", "1"]) == 0
    shown = capsys.readouterr()
    assert "not a sandbox" in shown.err and "the real project" in shown.err and "environment variables" in shown.err
    assert "It never blocked here. If it is a guard, replay an event that it should stop." in shown.out
    event = script.project / "event.json"
    event.write_text(json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "rm -rf build"}}), encoding="utf-8")
    assert main(["replay", str(event), *base]) == 1
    shown = capsys.readouterr()
    assert "It ended with 1, which counts as a failed hook" in shown.out
    assert "does it to the real file" in shown.err


def test_files_left_and_time_limit(galgori, script):
    _, _, found = one(galgori, script, "PostToolUse", script("open('hook.log', 'w').close()\nos.makedirs('out', exist_ok=True)\nopen('out/x', 'w').close()\n"), matcher="Edit")
    assert found["files-left"]["message"] == "It leaves files in the project: hook.log, out/x."
    code, ran, found = one(galgori, script, "PostToolUse", script("time.sleep(20)\n", timeout=0.6), matcher="Edit")
    assert (code, ran["runs"], ran["effects"]) == (1, 1, {"ordinary": "timeout"})
    assert "within its limit of 0.6 s" in found["no-end"]["message"]


@pytest.mark.parametrize(("flag", "expected"), [([], True), (["-P"], False)])
def test_planted_module(galgori, script, flag, expected):
    handler = {"type": "command", "command": sys.executable, "args": [*flag, "-c", "import json, sys"]}
    code, _, found = one(galgori, script, "PreToolUse", handler, matcher="Bash")
    assert ("runs-project-files" in found, "python-imports-project" in found, code) == (expected, expected, int(expected))
    if expected:
        assert "json.py" in found["runs-project-files"]["message"]


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX PATH and shell")
def test_shell_hooks(galgori, script, monkeypatch):
    monkeypatch.setenv("PATH", "." + os.pathsep + os.environ["PATH"])
    _, _, found = one(galgori, script, "PostToolUse", {"type": "command", "command": "jq . >/dev/null 2>&1; exit 0"})
    assert "in the project: jq." in found["runs-project-files"]["message"]
    monkeypatch.undo()
    _, _, found = one(galgori, script, "PostToolUse", {"type": "command", "command": "test -d $CLAUDE_PROJECT_DIR || exit 3"})
    assert 'called "my project" the answer is fail instead of nothing' in found["space-in-path"]["message"]
    _, _, found = one(galgori, script, "PostToolUse", {"type": "command", "command": "sleep 30 & echo started"})
    assert "galgori stopped it" in found["left-running"]["message"]


def test_parallel_runs(galgori, script):
    body = f"lock = {str(script.project / 'lock')!r}\ntry:\n    os.mkdir(lock)\nexcept FileExistsError:\n    print('busy', file=sys.stderr); sys.exit(2)\ntime.sleep(1)\nos.rmdir(lock)\n"
    _, ran, found = one(galgori, script, "SubagentStart", script(body))
    assert ran["effects"]["four at once"] == "differs"
    assert "not-parallel" in found


def test_nothing_runs_without_consent_or_when_skipped(tmp_path, capsys):
    mark = tmp_path / "ran"
    file = tmp_path / "s.json"
    command = f'"{sys.executable}" -c "open(r\'{mark}\', \'w\')" curl'
    file.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": command}, {"type": "http", "url": "https://example.com"}]}]}}), encoding="utf-8")
    base = ["try", "--settings", str(file), "--project", str(tmp_path), "--repeat", "1"]
    assert main(base) == 2
    shown = capsys.readouterr().err
    assert "These 1 hooks would run:" in shown and "may reach outside" in shown and "really runs it" in shown
    assert main([*base, "--yes-run", "--skip", "CURL"]) == 0
    shown = capsys.readouterr().out
    assert 'not run: skipped by --skip "CURL"' in shown and "type http is not a command" in shown and "0 hooks were run." in shown
    assert not mark.exists()


def test_settings_file_is_not_touched(galgori, script, tmp_path):
    one(galgori, script, "Stop", script("pass\n"))
    before = (tmp_path / "settings.json").stat().st_mtime_ns
    main(["try", "--settings", str(tmp_path / "settings.json"), "--project", str(script.project), "--yes-run", "--repeat", "1"])
    assert (tmp_path / "settings.json").stat().st_mtime_ns == before
