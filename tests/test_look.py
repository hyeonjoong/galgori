import json
import os
import sys
from pathlib import Path

import pytest

from galgori.cli import main
from galgori.look import check, tokens, unquoted_placeholder
from galgori.settings import matches, read

OK = {"type": "command", "command": "echo hello"}


def codes(result, index=0):
    return [f["code"] for f in result["hooks"][index]["findings"]]


def group(matcher=None, **handler):
    return [{**({} if matcher is None else {"matcher": matcher}), "hooks": [{**OK, **handler}]}]


@pytest.mark.parametrize(
    ("event", "matcher", "expected"),
    [
        ("PreToolUse", "Bash", []),
        ("PreToolUse", "Edit|Write", []),
        ("PreToolUse", "Edit, Write", []),
        ("PreToolUse", "*", []),
        ("PreToolUse", "", []),
        ("PreToolUse", "^Notebook", []),
        ("PreToolUse", "mcp__memory__.*", []),
        ("PreToolUse", "mcp__memory__create_entities", []),
        ("PreToolUse", "bash", ["matcher-never"]),
        ("PreToolUse", "mcp__memory", ["matcher-never"]),
        ("PreToolUse", "mcp__memory__", ["matcher-never"]),
        ("PreToolUse", "^bash$", ["matcher-never"]),
        ("PreToolUse", "Edit.*", ["matcher-too-wide"]),
        ("PreToolUse", "(Edit|Write)", ["matcher-too-wide"]),
        ("PreToolUse", "^(Edit|Write)$", []),
        ("PreToolUse", "*Bash", ["matcher-invalid"]),
        ("Stop", "Bash", ["matcher-ignored"]),
        ("Stop", "*", []),
        ("SessionStart", "startup|resume", []),
        ("SessionStart", "start", ["matcher-never"]),
        ("SubagentStop", "my-agent", []),
        ("FileChanged", ".envrc|.env", []),
        ("FileChanged", "^\\.env", ["matcher-file-pattern"]),
        ("PreToolCall", "Bash", ["unknown-event"]),
    ],
)
def test_matchers(galgori, event, matcher, expected):
    _, result = galgori("look", {event: group(matcher)})
    assert codes(result) == expected


def test_words_for_a_wide_and_a_wrong_matcher(galgori):
    _, result = galgori("look", {"PreToolUse": group("Edit.*") + group("bash")})
    wide, wrong = (h["findings"][0] for h in result["hooks"])
    assert "also matches NotebookEdit." in wide["message"]
    assert wide["fix"] == 'Write "^(?:Edit.*)$" for whole names only.'
    assert wrong["fix"] == 'Did you mean "Bash"? Case matters.'


def test_matcher_rules_of_the_reference():
    assert matches("PreToolUse", "Edit.*", "NotebookEdit")
    assert not matches("PreToolUse", "Edit", "NotebookEdit")
    assert not matches("PreToolUse", "mcp__brave-search", "mcp__brave-search__web")
    assert matches("PreToolUse", "Edit , Write", "Write")
    assert not matches("StopFailure", "rate_limit,unknown", "unknown")  # a comma is no separator on this event
    assert matches("Stop", "nonsense", "")


@pytest.mark.parametrize(
    ("handler", "event", "expected"),
    [
        ({"timeout": 5000}, "PreToolUse", ["timeout-unit"]),
        ({"timeout": 600}, "PreToolUse", []),
        ({"timeout": "5"}, "PreToolUse", ["timeout-value"]),
        ({"timeout": 0}, "PreToolUse", ["timeout-value"]),
        ({"if": "Bash(git *)"}, "Stop", ["if-never"]),
        ({"if": "Bash(git *)"}, "PreToolUse", []),
        ({"async": True}, "PreToolUse", ["async-cannot-block"]),
        ({"async": True}, "PostToolUse", []),
        ({"once": True}, "PreToolUse", ["once-ignored"]),
        ({"type": "shell"}, "PreToolUse", ["handler-type"]),
        ({"command": ""}, "PreToolUse", ["command-missing"]),
        ({"command": None}, "PreToolUse", ["command-missing"]),
        ({"command": "echo 'open"}, "PreToolUse", ["command-quotes"]),
        ({"command": "no-such-program-here --x"}, "PreToolUse", ["command-not-found"]),
        ({"command": "A=1 no-such-program-here | cat"}, "PreToolUse", ["command-not-found"]),
        ({"command": "if true; then no-such-program-here; fi"}, "PreToolUse", []),
        ({"command": "node script.js", "args": ["--x"]}, "PreToolUse", ["command-not-found"]),
        ({"command": "$SOMETHING/hook"}, "PreToolUse", []),
    ],
)
def test_fields(galgori, handler, event, expected):
    _, result = galgori("look", {event: group(**handler)})
    assert codes(result) == expected


@pytest.mark.parametrize(
    ("words", "found"),
    [("-m tool", True), ("-c pass", True), ("-um tool", True), ("-W ignore -m tool", True), ("-P -m tool", False), ("-uP -m tool", False), ("-I -c pass", False), ("--version", False)],
)
def test_python_import_path(galgori, words, found):
    _, result = galgori("look", {"PreToolUse": group(command=sys.executable, args=words.split())})
    assert ("python-imports-project" in codes(result)) is found


def test_paths(galgori, tmp_path):
    place = tmp_path / "my hooks"
    place.mkdir()
    hook = place / "guard.sh"
    hook.write_text("#!/bin/sh\n", encoding="utf-8")
    hook.chmod(0o755)
    path = hook.as_posix()
    bare = "$CLAUDE_PROJECT_DIR/hooks/x.sh"
    _, result = galgori("look", {"PreToolUse": group(command=path) + group(command=f'"{path}"') + group(command=f"echo {bare}") + group(command=f'echo "{bare}"') + group(command="echo", args=["$CLAUDE_PROJECT_DIR/x"])})
    assert [codes(result, i) for i in range(5)] == [["path-spaces"], [], ["path-unquoted"], [], ["placeholder-braces"]]


def test_missing_and_relative_script(galgori, tmp_path):
    (tmp_path / "here.py").write_text("", encoding="utf-8")
    python = sys.executable
    _, result = galgori("look", {"Stop": group(command=python, args=["gone.py"]) + group(command=python, args=["here.py"]) + group(command=python, args=["${CLAUDE_PROJECT_DIR}/here.py"])})
    assert [codes(result, i) for i in range(3)] == [["script-missing"], ["path-relative"], []]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no executable bit")
def test_not_executable(galgori, tmp_path):
    file = tmp_path / "hook.sh"
    file.write_text("#!/bin/sh\n", encoding="utf-8")
    file.chmod(0o644)
    _, result = galgori("look", {"Stop": group(command=str(file))})
    assert codes(result) == ["not-executable"]


def test_project_is_taken_from_the_settings_file(tmp_path, capsys):
    place = tmp_path / "work" / ".claude"
    (place / "hooks").mkdir(parents=True)
    (place / "hooks" / "x.py").write_text("", encoding="utf-8")
    handler = {"type": "command", "command": sys.executable, "args": ["${CLAUDE_PROJECT_DIR}/.claude/hooks/x.py"]}
    (place / "settings.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [handler]}]}}), encoding="utf-8")
    assert main(["look", "--settings", str(place / "settings.json")]) == 0
    assert "nothing found" in capsys.readouterr().out


def test_quotes_and_words():
    assert unquoted_placeholder("python3 $CLAUDE_PROJECT_DIR/x")
    assert unquoted_placeholder("python3 '' ${CLAUDE_PLUGIN_ROOT}/x")
    assert not unquoted_placeholder('python3 "$CLAUDE_PROJECT_DIR"/x')
    assert not unquoted_placeholder("echo \\$CLAUDE_PROJECT_DIR")
    assert tokens("a|b && c 'd e'") == ["a", "|", "b", "&&", "c", "d e"]


@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        ({"command": "Write-Output 'it''s'", "shell": "powershell"}, []),
        ({"command": "# don't touch this\necho hello"}, []),
        ({"command": "# don't touch this\nno-such-program-here"}, ["command-not-found"]),
        ({"command": "cat <<'EOF'\nit's fine\nEOF"}, []),
        ({"command": "echo hello # it's fine"}, []),
        ({"command": "env -u FOO echo hello"}, []),
        ({"command": "env FOO=1 no-such-program-here"}, ["command-not-found"]),
        ({"command": "f() { cat > /dev/null; }; f"}, []),
        ({"command": "echo 'open"}, ["command-quotes"]),
        ({"type": ["command"]}, ["handler-type"]),
    ],
)
def test_commands_that_cannot_be_read_are_not_called_broken(galgori, handler, expected):
    _, result = galgori("look", {"PreToolUse": group("Bash", **handler)})
    assert codes(result) == expected


def test_counts_exit_codes_and_text(tmp_path, capsys):
    file = tmp_path / "s.json"
    file.write_text(json.dumps({"hooks": {"Stop": group("Bash"), "Stopp": group()}}), encoding="utf-8")
    base = ["look", "--settings", str(file), "--project", str(tmp_path)]
    assert main(base) == 1
    shown = capsys.readouterr().out
    assert "2 hooks, 1 errors, 1 warnings, 0 notes. Nothing was run." in shown
    assert 'fix: Did you mean "Stop"?' in shown
    assert main([*base, "--event", "Stop"]) == 0
    assert main([*base, "--event", "Stop", "--fail-on", "warn"]) == 1


def test_broken_settings(tmp_path, capsys):
    file = tmp_path / "s.json"
    for text, code in [("{", "settings-unreadable"), ("[]", "settings-shape"), ('{"hooks": {"Stop": {}}}', "settings-shape"), ('{"hooks": {"Stop": [{"command": "x"}]}}', "settings-shape")]:
        file.write_text(text, encoding="utf-8")
        assert main(["look", "--settings", str(file), "--json"]) == 1
        assert [p["code"] for p in json.loads(capsys.readouterr().out)["problems"]] == [code]
    assert main(["look", "--settings", str(tmp_path / "none.json")]) == 2
    assert main(["look", "--command", "x"]) == 2


@pytest.mark.skipif(os.name == "nt", reason="the examples use python3 and a POSIX shell")
def test_example_settings():
    """The faults planted in examples/ that can be seen without running anything."""
    project = Path(__file__).parent.parent / "examples"
    hooks, problems = read(project / ".claude" / "settings.json")
    for hook in hooks:
        check(hook, project)
    assert (len(hooks), problems) == (17, [])
    assert {f.code for h in hooks for f in h.findings} == {
        "path-unquoted", "script-missing", "python-imports-project", "command-not-found", "matcher-never", "matcher-too-wide", "matcher-ignored", "unknown-event"}
    clean = [h.command.split("/")[-1] for h in hooks if not h.findings]
    assert clean[:1] == ["good_guard.py"] and clean[-2:] == ["good_context.py", "good_stop.py"]
