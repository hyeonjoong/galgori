import json

import pytest

from galgori import spec
from galgori.verdict import Run, judge, parse


def outcome(event, code, out="", err="why", blocks=False):
    verdict = judge(event, Run(code, out if isinstance(out, str) else json.dumps(out), err, 0.1), blocks, 600)
    return verdict.effect, [p[1] for p in verdict.problems]


def pre(**inner):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **inner}}


@pytest.mark.parametrize(
    ("event", "code", "out", "expected"),
    [
        ("PreToolUse", 0, "", ("nothing", [])),
        ("PreToolUse", 2, "", ("block", [])),
        ("PreToolUse", 1, "", ("fail", ["exit-other"])),
        ("PreToolUse", 127, "", ("fail", ["cannot-start"])),
        ("PreToolUse", 0, pre(permissionDecision="deny"), ("block", [])),
        ("PreToolUse", 0, pre(permissionDecision="ask"), ("ask", [])),
        ("PreToolUse", 1, pre(permissionDecision="deny"), ("block", [])),  # valid JSON decides, the code is ignored
        ("PreToolUse", 2, pre(permissionDecision="allow"), ("block", [])),
        ("PreToolUse", 0, pre(permissionDecision="block"), ("fail", ["output-value"])),
        ("PreToolUse", 0, {"decision": "block", "reason": "x"}, ("block", ["output-old"])),
        ("PreToolUse", 0, {"permissionDecision": "deny"}, ("nothing", ["output-place"])),
        ("PreToolUse", 0, {"hookSpecificOutput": {"permissionDecision": "deny"}}, ("fail", ["output-event-name"])),
        ("PreToolUse", 0, "log line\n" + json.dumps(pre(permissionDecision="deny")), ("fail", ["output-mixed"])),
        ("PreToolUse", 0, json.dumps({"a": 1}) + "\n" + json.dumps(pre(permissionDecision="deny")), ("fail", ["output-broken"])),
        ("PreToolUse", 0, "{'decision': 'block'}", ("fail", ["output-broken"])),
        ("PreToolUse", 0, "just a log line", ("nothing", [])),
        ("PostToolUse", 2, "", ("context", [])),  # the reference recommends this to show stderr to Claude
        ("PostToolUseFailure", 2, "", ("context", [])),
        ("PostToolUse", 0, {"decision": "block", "reason": "x"}, ("context", [])),
        ("SessionStart", 2, "", ("other", ["exit2-no-block"])),
        ("UserPromptSubmit", 0, {"decision": "block", "reason": "x", "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True}}, ("block", [])),
        ("Setup", 0, {"hookSpecificOutput": {"hookEventName": "Setup", "additionalContext": "x"}}, ("nothing", ["output-field"])),
        ("PreSkillShellCommand", 0, pre(permissionDecision="ask"), ("block", [])),
        ("PreSkillShellCommand", 0, pre(permissionDecision="allow"), ("nothing", [])),
        ("PreSkillShellCommand", 0, pre(updatedInput={"command": "ls"}), ("block", [])),
        ("Stop", 0, {"continue": False}, ("stop", [])),
        ("Notification", 0, {"continue": False}, ("nothing", ["output-field"])),
        ("TaskCreated", 0, {"continue": False}, ("nothing", ["output-field"])),
        ("Elicitation", 0, {"hookSpecificOutput": {"hookEventName": "Elicitation", "action": "decline"}}, ("block", [])),
        ("Elicitation", 1, {"hookSpecificOutput": {"hookEventName": "Elicitation", "action": "decline"}}, ("fail", ["output-exit", "exit-other"])),
        ("WorktreeRemove", 1, "", ("fail", ["worktree-remove"])),
        ("WorktreeCreate", 0, {"hookSpecificOutput": {"hookEventName": "WorktreeCreate", "worktreePath": "/x"}}, ("fail", ["worktree-path"])),
        ("PermissionRequest", 0, {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "deny"}}}, ("block", [])),
        ("PermissionRequest", 0, {"decision": "block"}, ("nothing", ["output-field"])),
        ("Notification", 0, {"decision": "block"}, ("nothing", ["output-field"])),
        ("Stop", 0, {"decision": "approve"}, ("fail", ["output-value"])),
        ("Stop", 0, {"continue": "false"}, ("fail", ["output-type"])),
        ("Notification", 0, {"sistemMessage": "x"}, ("nothing", ["output-field"])),
        ("SessionStart", 0, "context line", ("context", [])),
        ("WorktreeCreate", 0, "/some/path", ("other", [])),
        ("WorktreeCreate", 0, "", ("fail", ["worktree-path"])),
    ],
)
def test_table_of_the_reference(event, code, out, expected):
    assert outcome(event, code, out) == expected


def test_missing_script_blocks_before_tools_but_not_at_stop():
    err = "python3: can't open file 'x.py'"
    assert outcome("PreToolUse", 2, "", err) == ("block", ["script-missing"])
    assert outcome("Stop", 2, "", err) == ("fail", ["script-missing"])


def test_details():
    assert outcome("PreToolUse", 2, "", "") == ("block", ["block-silent"])
    assert outcome("PreToolUse", 2, "", "usage: x\nx: error: unknown option") == ("block", ["usage-exit"])
    long = {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": "a" * 10_001}}
    assert outcome("Stop", 0, long) == ("context", ["output-long"])
    message = judge("PreToolUse", Run(1, "", "boom", 0.1), True, 600).problems[0][2]
    assert 'With "onFailure": "block" the action is stopped. It said: "boom"' in message
    assert [judge("Stop", Run(None, "", "", 2.0), False, limit).problems[0][:2] for limit in (2, 600)] == [("error", "no-end"), ("warn", "slow-end")]


def test_what_a_failure_does_depends_on_the_event():
    def text(event, code, blocks):
        return judge(event, Run(code, "", "", 3.0), blocks, 2).problems[0][2]

    assert "The action goes ahead" in text("PreToolUse", 1, False)
    assert 'With "onFailure": "block" the action is stopped.' in text("PreToolUse", None, True)
    assert "The action goes ahead" in text("Stop", 1, True)  # onFailure has no effect there
    assert "that blocks the switch" in text("PreModelSwitch", None, False)
    assert outcome("PostToolUse", 2, "", "") == ("context", ["block-silent"])


def test_parse():
    assert parse("[1]")[0] == parse('"text"')[0] == parse('{"a": 1}\n{"b": 2}')[0] == "plain"
    assert parse(' {"a": 1}\n')[0] == "json"
    assert parse("{" * 5000 + "}")[0] == "broken"


def test_all_35_events_have_a_sample():
    from galgori.inputs import SPECIFIC

    assert len(spec.EVENTS) == len(SPECIFIC) == 35
    assert {e for e, r in spec.EVENTS.items() if r.matcher != "none"} == set(spec.MATCHED_FIELD)
