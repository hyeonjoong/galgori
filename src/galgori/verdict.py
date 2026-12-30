"""What Claude Code would do with one run of a hook, following the exit code and output rules of the reference."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from galgori import spec


@dataclass
class Run:
    code: int | None  # None when it was stopped for taking too long
    out: str
    err: str
    seconds: float
    left_running: bool = False


@dataclass
class Verdict:
    effect: str  # nothing, context, block, allow, ask, stop, fail, timeout, other, cannot tell
    problems: list[tuple[str, str, str, str]] = field(default_factory=list)  # level, code, message, fix

    @property
    def failed(self) -> bool:
        return self.effect in ("fail", "timeout")


def parse(out: str) -> tuple[str, dict[str, Any] | None]:
    """blank, plain, json or broken, by the rules under "Exit code 0"."""
    text = out.strip()
    if not text:
        return "blank", None
    if not (text.startswith("{") and text.endswith("}")):
        return "plain", None
    try:
        value = json.loads(text)
        return "json", value
    except (ValueError, RecursionError):
        pass
    values = []
    for line in text.splitlines():
        if line.strip():
            try:
                values.append(json.loads(line))
            except (ValueError, RecursionError):
                return "broken", None
    return ("broken" if any(_is_output(v) for v in values) else "plain"), None


def _is_output(value: Any) -> bool:
    return isinstance(value, dict) and bool(spec.OUTPUT_FIELDS & value.keys())


def hidden_json(out: str) -> bool:
    """Is there an answer for Claude Code inside other text?"""
    decoder = json.JSONDecoder()
    at = -1
    for _ in range(50):
        at = out.find("{", at + 1)
        if at < 0:
            return False
        try:
            if _is_output(decoder.raw_decode(out, at)[0]):
                return True
        except (ValueError, RecursionError):
            continue
    return False


def fields(event: str, answer: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """Problems with the fields of a JSON answer. Level "error" means the answer or its decision is lost."""
    rules, found = spec.EVENTS[event], []
    allowed = ", ".join(rules.specific) or "none"
    for key, value in answer.items():
        if key in spec.UNIVERSAL:
            if not isinstance(value, spec.UNIVERSAL[key]):
                found.append(("error", "output-type", f'"{key}" is {json.dumps(value)[:40]}. It must be {"true or false" if spec.UNIVERSAL[key] is bool else "text"}.', "Fix the value."))
            elif key == "continue" and value is False and event in spec.CONTINUE_IGNORED:
                found.append(("warn", "output-field", f'"continue" is not read on {event}, so nothing is stopped.', "Leave it out."))
        elif key == "decision":
            if event == "PreToolUse" and value in ("block", "approve"):
                found.append(("note", "output-old", '"decision" at the top level is the old form for PreToolUse. It still works.', 'Use hookSpecificOutput.permissionDecision with "deny" or "allow".'))
            elif not rules.decision:
                found.append(("error", "output-field", f'"decision" is not read on {event}, so it has no effect.', f"Fields for this event inside hookSpecificOutput: {allowed}."))
            elif value != "block":
                found.append(("error", "output-value", f'"decision" is {json.dumps(value)[:40]}. The only value is "block".', "To let the action go ahead, leave the field out."))
        elif key == "reason":
            if "decision" not in answer:
                found.append(("note", "output-field", '"reason" without "decision" has no effect.', "Add the decision or drop the reason."))
        elif key == "hookSpecificOutput":
            found += _specific(event, value, rules, allowed)
        elif key in rules.specific:
            found.append(("error", "output-place", f'"{key}" is at the top level, where it is not read.', f'Put it inside "hookSpecificOutput" together with "hookEventName": "{event}".'))
        else:
            found.append(("warn", "output-field", f'"{key}" is not an output field in the documentation.', "Remove it or check the spelling."))
    return found


def _specific(event: str, value: Any, rules: spec.Event, allowed: str) -> list[tuple[str, str, str, str]]:
    if not isinstance(value, dict):
        return [("error", "output-type", '"hookSpecificOutput" must be an object.', "Fix the value.")]
    found = []
    name = value.get("hookEventName")
    if name != event and not (event == "PreSkillShellCommand" and name == "PreToolUse"):
        found.append(("error", "output-event-name", f'"hookEventName" is {json.dumps(name)[:40]}, but the event is {event}.', f'Set "hookEventName": "{event}".'))
    for key, inner in value.items():
        if key == "hookEventName":
            continue
        if key not in rules.specific:
            found.append(("error", "output-field", f'"{key}" is not a field for {event}.', f"Fields for this event inside hookSpecificOutput: {allowed}."))
            continue
        choices = spec.VALUES.get((event, key))
        if choices and inner not in choices:
            found.append(("error", "output-value", f'"{key}" is {json.dumps(inner)[:40]}. It must be one of {", ".join(choices)}.', "Fix the value."))
        if event == "PermissionRequest" and (not isinstance(inner, dict) or inner.get("behavior") not in ("allow", "deny")):
            found.append(("error", "output-value", '"decision" must be an object with "behavior": "allow" or "deny".', "Fix the value."))
        if key == "additionalContext" and not isinstance(inner, str):
            found.append(("error", "output-type", '"additionalContext" must be text.', "Fix the value."))
        elif key == "additionalContext" and len(inner) > spec.CONTEXT_LIMIT:
            found.append(("warn", "output-long", f'"additionalContext" has {len(inner):,} characters. Above {spec.CONTEXT_LIMIT:,} Claude sees a file name and a preview.', "Shorten it."))
    return found


def effect_of(event: str, answer: dict[str, Any]) -> str:
    """What the answer does. Fields that the event does not read count for nothing."""
    rules, inner = spec.EVENTS[event], answer.get("hookSpecificOutput")
    inner = {k: v for k, v in inner.items() if k in rules.specific} if isinstance(inner, dict) else {}
    decision = answer.get("decision") if rules.decision else None
    if answer.get("continue") is False and event not in spec.CONTINUE_IGNORED:
        return "stop"
    choice = inner.get("permissionDecision") or inner.get("action")
    if event == "PermissionRequest" and isinstance(inner.get("decision"), dict):
        choice = inner["decision"].get("behavior")
    if event == "PreSkillShellCommand":  # this event can only block, and a wish to ask or to change the command blocks too
        return "block" if decision == "block" or choice in ("deny", "ask", "defer") or "updatedInput" in inner else "nothing"
    if decision == "block" and event in spec.TELLS_CLAUDE:
        return "context"
    if decision == "block" or choice in ("deny", "decline", "cancel"):
        return "block"
    if (decision == "approve" and event == "PreToolUse") or choice in ("allow", "accept"):
        return "allow"
    if choice in ("ask", "defer"):
        return "ask"
    if inner.get("additionalContext"):
        return "context"
    return "nothing"


PLAIN_IS_CONTEXT = ("UserPromptSubmit", "UserPromptExpansion", "SessionStart", "PostModelSwitch", "PreCompact")


def last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:160] if lines else ""


def judge(event: str, run: Run, blocks_on_failure: bool = False, limit: float = 0) -> Verdict:
    rules = spec.EVENTS[event]
    said = f' It said: "{last_line(run.err)}"' if last_line(run.err) else ""
    blocks_on_failure = blocks_on_failure and event not in spec.ON_FAILURE_IGNORED
    after = 'With "onFailure": "block" the action is stopped.' if blocks_on_failure else "The action goes ahead as if there were no hook."
    if run.code is None:
        late = "On this event that blocks the switch." if event == "PreModelSwitch" else after
        if run.seconds < limit:  # stopped by the bench, not by the limit of the hook
            text = f"It was still running after {run.seconds:.1f} s, when galgori stopped it. The limit of the hook is {limit:g} s, and Claude waits that long.{said}"
            return Verdict("timeout", [("warn", "slow-end", text, "Look for a read or a request without a time limit, or set a shorter timeout. --max-seconds lets galgori wait longer.")])
        return Verdict("timeout", [("error", "no-end", f"It did not finish within its limit of {limit:g} s, so its answer is thrown away. {late}{said}", "Look for a read or a request without a time limit.")])
    kind, answer = parse(run.out)
    problems: list[tuple[str, str, str, str]] = []
    lost = False
    if event == "WorktreeCreate":
        if run.code or kind == "blank":
            printed = "no path" if kind == "blank" else "a path"
            return Verdict("fail", [("error", "worktree-path", f"It ended with {run.code} and printed {printed}, so no worktree can be created.{said}", "Print the path of the new folder as the last line and exit 0.")])
        if kind == "json":
            return Verdict("fail", [("error", "worktree-path", "It printed JSON. From a command hook Claude Code takes the last line as the path.", "Print only the path of the new folder.")])
        return Verdict("other")
    if event == "WorktreeRemove" and run.code:
        return Verdict("fail", [("error", "worktree-remove", f"It ended with {run.code}. Any code but 0 makes the removal fail if the folder is still there.{said}", "Remove the folder and exit 0.")])
    advice = "Print one JSON object and nothing else. Build it with a JSON library, not by joining text."
    if kind == "json" and answer is not None:
        problems = fields(event, answer)
        lost = any(level == "error" and code in ("output-type", "output-event-name", "output-value") for level, code, _, _ in problems)
        if run.code and event in ("Elicitation", "ElicitationResult") and "hookSpecificOutput" in answer:
            lost = True
            problems.append(("error", "output-exit", f'"hookSpecificOutput" is read on {event} only after exit code 0, and this ended with {run.code}.', "Exit 0 when you print JSON."))
    elif kind == "broken":
        lost = True
        problems.append(("error", "output-broken", f"The output starts and ends like JSON but cannot be read, so the decision in it is lost. {after}", advice))
    elif kind == "plain" and hidden_json(run.out):
        lost = True
        problems.append(("error", "output-mixed", "There is other text around the JSON. Claude Code reads all of it as plain text and the decision is lost.", "Send everything but the JSON to stderr, also what a shell profile prints."))
    if run.code == 2:
        missing = kind == "blank" and any(s in run.err.lower() for s in ("no such file", "can't open"))
        if missing:
            ignored = event in ("Stop", "SubagentStop", "TaskCompleted", "TeammateIdle")
            result = "On this event Claude Code takes it for a missing script and goes on." if ignored else f"Exit code 2 {rules.exit2}, for every input."
            return Verdict("fail" if ignored or not rules.can_block else "block", [*problems, ("error", "script-missing", f"The script could not be opened and the program ended with 2. {result}{said}", "Fix the path.")])
        if "usage:" in run.err.lower() and "error:" in run.err.lower():
            problems.append(("error", "usage-exit", f"The program did not understand its own options and ended with 2. Exit code 2 {rules.exit2}.{said}", "Fix the options in the command."))
        if event in spec.TELLS_CLAUDE:
            if not run.err.strip() and answer is None:
                problems.append(("warn", "block-silent", "It ended with 2 and wrote nothing to stderr, so Claude is told nothing.", "Write the reason to stderr before exit 2."))
            return Verdict("context", problems)
        if not rules.can_block:
            problems.append(("warn", "exit2-no-block", f"It ended with 2, but on {event} that {rules.exit2}.", "Use an event that can block, or the JSON fields of this event." if rules.specific else "Use an event that can block."))
            return Verdict("other", problems)
        if not run.err.strip() and (answer is None or not effect_of(event, answer) == "block"):
            problems.append(("warn", "block-silent", "It blocks without saying why. Claude gets no reason and may try again.", "Write the reason to stderr before exit 2."))
        if answer is not None and effect_of(event, answer) == "stop" and event in ("Stop", "SubagentStop"):
            return Verdict("stop", problems)
        return Verdict("block", problems)
    if run.code != 0 and (kind != "json" or lost or blocks_on_failure):
        if run.code in (126, 127) or "command not found" in run.err:
            problems.append(("error", "cannot-start", f"The command could not start (exit code {run.code}). {after}{said}", "Fix the path, the quotes or the permissions."))
        else:
            advice = "To stop the action use exit 2 and write the reason to stderr." if rules.can_block else "Handle this input and exit 0."
            problems.append(("error", "exit-other", f"It ended with {run.code}, which counts as a failed hook and not as a decision. {after}{said}", advice))
        return Verdict("fail", problems)
    if lost:
        return Verdict("fail", problems)
    if answer is not None:
        return Verdict(effect_of(event, answer), problems)
    return Verdict("context" if kind == "plain" and event in PLAIN_IS_CONTEXT else "nothing", problems)
