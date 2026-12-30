"""Find hooks in settings files. Reads only."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from galgori import spec

EXACT = re.compile(r"[A-Za-z0-9_\-, |]*")
EXACT_NARROW = re.compile(r"[A-Za-z0-9_|]*")  # FileChanged and StopFailure


@dataclass
class Finding:
    level: str  # error, warn or note
    code: str
    message: str
    fix: str = ""
    inputs: list[str] = field(default_factory=list)


@dataclass
class Hook:
    event: str
    handler: dict[str, Any]
    matcher: str = ""
    source: str = "command line"
    findings: list[Finding] = field(default_factory=list)

    @property
    def command(self) -> str:
        value = self.handler.get("command")
        return value if isinstance(value, str) else ""

    @property
    def shown(self) -> str:
        args = self.handler.get("args")
        text = " ".join([self.command, *(str(a) for a in args)]) if isinstance(args, list) else self.command
        text = " ".join(text.split()) or f"({self.handler.get('type', 'no type')} hook)"
        return text if len(text) <= 100 else text[:97] + "..."

    @property
    def limit(self) -> float:
        value = self.handler.get("timeout")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return float(value)
        return spec.EVENTS[self.event].timeout if self.event in spec.EVENTS else 600.0

    def add(self, level: str, code: str, message: str, fix: str = "", inputs: list[str] | None = None) -> None:
        """Add a finding, or only its inputs when the same one is already there."""
        same = next((f for f in self.findings if (f.level, f.code, f.message) == (level, code, message)), None)
        if same:
            same.inputs += inputs or []
        else:
            self.findings.append(Finding(level, code, message, fix, inputs or []))


def default_files(project: Path) -> list[Path]:
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    found = [config / "settings.json", project / ".claude" / "settings.json", project / ".claude" / "settings.local.json"]
    return [p for p in dict.fromkeys(found) if p.is_file()]


def read(path: Path) -> tuple[list[Hook], list[Finding]]:
    """Hooks in one file, and what is wrong with the file itself."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as error:
        return [], [Finding("error", "settings-unreadable", f"{path} cannot be read as JSON: {error}", "Fix the file. Until then no hook in it can be checked.")]
    problems: list[Finding] = []
    hooks: list[Hook] = []

    def wrong(where: str, wanted: str) -> None:
        problems.append(Finding("error", "settings-shape", f"{path}: {where} must be {wanted}.", f"See the configuration section of {spec.DOCS}"))

    if not isinstance(data, dict):
        wrong("the file", "a JSON object")
        return hooks, problems
    if data.get("disableAllHooks") is True:
        problems.append(Finding("warn", "all-disabled", f"{path} sets disableAllHooks, so hooks may not run at all.", "Remove the setting if you want hooks."))
    events = data.get("hooks", {})
    if not isinstance(events, dict):
        wrong("hooks", "an object with event names as keys")
        return hooks, problems
    for event, groups in events.items():
        if not isinstance(groups, list):
            wrong(f"hooks.{event}", "a list")
            continue
        for index, group in enumerate(groups):
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list):
                wrong(f"hooks.{event}[{index}]", 'an object with a "hooks" list inside')
                continue
            matcher = group.get("matcher", "")
            if not isinstance(matcher, str):
                wrong(f"hooks.{event}[{index}].matcher", "text")
                continue
            for handler in handlers:
                if isinstance(handler, dict):
                    hooks.append(Hook(event, handler, matcher, str(path)))
                else:
                    wrong(f"hooks.{event}[{index}].hooks", "a list of objects")
    return hooks, problems


def split_matcher(event: str, matcher: str) -> list[str] | None:
    """The exact names in a matcher, or None if it is a regular expression. An empty list matches everything."""
    if matcher in ("", "*"):
        return []
    narrow = event in ("FileChanged", "StopFailure")
    if not (EXACT_NARROW if narrow else EXACT).fullmatch(matcher):
        return None
    return [part.strip() for part in (matcher.split("|") if narrow else re.split(r"[|,]", matcher)) if part.strip()]


def compile_matcher(matcher: str) -> re.Pattern[str]:
    """JavaScript and Python agree on what matchers normally use. Named groups are written differently."""
    if len(matcher) > 500:
        raise re.error("longer than 500 characters")
    return re.compile(re.sub(r"\(\?<(?=[A-Za-z_])", "(?P<", matcher), re.ASCII)


def matches(event: str, matcher: str, value: str) -> bool:
    if event in spec.EVENTS and spec.EVENTS[event].matcher == "none":
        return True
    names = split_matcher(event, matcher)
    if names is None:
        try:
            return bool(compile_matcher(matcher).search(value))
        except re.error:
            return False
    return not names or value in names
