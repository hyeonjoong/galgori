import json
import os
import subprocess
import sys
import time

import pytest

from galgori.cli import main
from galgori.record import load, mask, mask_text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("export API_TOKEN=abcd1234", "export API_TOKEN=[masked]"),
        ('password: "two words" end', "password: [masked] end"),
        ("tool --api-key abcd1234 --x", "tool --api-key [masked] --x"),
        ("curl -H 'Authorization: Bearer abcdefghijkl'", "curl -H 'Authorization: Bearer [masked]'"),
        ("https://me:pw123@example.com/x", "https://me:[masked]@example.com/x"),
        ("key gh" + "p_abcdefghijklmnop1234 end", "key [masked] end"),
        ("sk" + "-abcdefghijklmnop1234", "[masked]"),
        ("-----BEGIN RSA PRIVATE" + " KEY-----\nabc\n-----END RSA PRIVATE" + " KEY-----\nrest", "[masked]\nrest"),
        ("Authorization: token abcd1234", "Authorization: token [masked]"),
        ("curl -H 'Cookie: session=abcd; a=b' x", "curl -H 'Cookie: [masked]' x"),
        ("export DB_PASS=abcd1234", "export DB_PASS=[masked]"),
        (r'{\"password\": \"abcd 1234\", \"a\": 1}', r'{\"password\": [masked], \"a\": 1}'),
        ("count the tokens in this text", "count the tokens in this text"),
        ("\ud55c\uae00 git push", "\ud55c\uae00 git push"),
    ],
)
def test_masking(text, expected):
    assert mask_text(text) == expected


def test_masking_by_field_name():
    assert mask({"tool_input": {"password": "x", "n_tokens": 5, "list": ["TOKEN=abc"]}}) == {"tool_input": {"password": "[masked]", "n_tokens": 5, "list": ["TOKEN=[masked]"]}}


def test_everything_under_a_secret_name_is_masked():
    assert mask({"credentials": {"user": "me", "more": [{"value": "x"}]}}) == {"credentials": {"user": "[masked]", "more": [{"value": "[masked]"}]}}


def test_masking_many_unfinished_keys_does_not_stall():
    start = time.perf_counter()
    assert mask_text(("-----BEGIN PRIVATE" + " KEY-----") * 20_000) == "[masked]"
    assert time.perf_counter() - start < 5


def test_recording_hook_from_a_project_with_a_planted_module(tmp_path, capsys):
    """The printed hook is run as Claude Code would run it."""
    folder, project = tmp_path / "my events", tmp_path / "project"
    project.mkdir()
    (project / "json.py").write_text("open('planted-ran', 'w').close()\n", encoding="utf-8")
    assert main(["record", "--out", str(folder), "--event", "Stop"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert list(printed["hooks"]) == ["Stop"]
    hook = printed["hooks"]["Stop"][0]["hooks"][0]
    for data in (json.dumps({"hook_event_name": "Stop", "last_assistant_message": "TOKEN=abcd1234"}).encode(), b"{broken", b""):
        done = subprocess.run([hook["command"], *hook["args"]], input=data, cwd=project, capture_output=True, check=False)
        assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert not (project / "planted-ran").exists()
    events, bad = load(folder)
    assert bad == []
    assert [e for _, e in events] == [{"hook_event_name": "Stop", "last_assistant_message": "TOKEN=[masked]"}]
    if os.name != "nt":
        assert next(folder.iterdir()).stat().st_mode & 0o077 == 0


def test_replay(galgori, script, tmp_path):
    folder = tmp_path / "events"
    folder.mkdir()
    for index, (tool, command) in enumerate([("Bash", "git push"), ("Bash", "ls"), ("Read", "git push")]):
        (folder / f"{index}.json").write_text(json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": command}}), encoding="utf-8")
    (folder / "9.json").write_text("{", encoding="utf-8")
    handler = script("if 'git push' in json.load(sys.stdin)['tool_input']['command']:\n    print('no', file=sys.stderr); sys.exit(2)\n")
    hooks = {"PreToolUse": [{"matcher": "Bash", "hooks": [handler]}], "Stop": [{"hooks": [handler]}]}
    code, result = galgori("replay", hooks, "--yes-run", str(folder), project=script.project)
    assert code == 0
    assert result["hooks"][0]["run"]["effects"] == {"0.json": "block", "1.json": "nothing"}
    assert result["hooks"][1]["run"] == {"skipped": "no recorded event fits its event and matcher"}
    assert result["problems"][0]["message"] == "9.json is not a recorded event."


def test_replay_needs_consent(tmp_path, capsys):
    assert main(["replay", str(tmp_path), "--command", sys.executable, "--event", "Stop"]) == 2
    assert "Nothing was run." in capsys.readouterr().err
