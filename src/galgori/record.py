"""Save real events with secrets masked, and read them back."""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

FILES_LIMIT = 500
MASK = "[masked]"
SECRET_KEY = re.compile(r"passw(?:or)?d|passphrase|secret|token|api[_-]?key|private[_-]?key|authorization|cookie|credential", re.I)
VALUES = (
    re.compile(r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]{0,30}PRIVATE KEY-----|\Z)"),
    re.compile(r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:gh[pousr]_|github_pat_|glpat-|xox[abeoprs]-|hf_|npm_|AKIA|ASIA|AIza)[A-Za-z0-9_-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]+)?"),
)
BEARER = re.compile(r"\b(Bearer|Basic)[ \t]{1,5}[A-Za-z0-9._~+/=-]{8,}", re.I)
HEADER = re.compile(r"\b(Authorization:[ \t]{0,5}(?:[A-Za-z]{1,20}[ \t]{1,5})?|Cookie:[ \t]{0,5})[^\r\n\"']{1,8000}", re.I)
URL_LOGIN = re.compile(r"(://[^\s/:@]{0,200}:)[^\s/@]{1,500}@")
ASSIGNED = re.compile(
    r"((?:passw(?:or)?d|passphrase|_pass|secret|token|api[_-]?key|private[_-]?key|credential)[A-Za-z0-9_-]{0,40}+\\{0,3}+[\"']?[ \t]{0,5}[:=][ \t]{0,5})"
    r"(\\{1,3}\"[^\"\n]{1,2000}\"|\"[^\"\n]{1,2000}\"|'[^'\n]{1,2000}'|[^\s\"',;]+)", re.I)
FLAG = re.compile(r"(?<![\w-])(--[a-z-]{0,30}(?:password|passphrase|secret|token|key)[ \t]{1,5})(\"[^\"\n]{1,2000}\"|'[^'\n]{1,2000}'|[^\s\"',;]+)", re.I)


def mask_text(text: str) -> str:
    for pattern in VALUES:
        text = pattern.sub(MASK, text)
    text = BEARER.sub(rf"\1 {MASK}", text)
    text = HEADER.sub(rf"\1{MASK}", text)
    text = URL_LOGIN.sub(rf"\1{MASK}@", text)
    text = FLAG.sub(rf"\1{MASK}", text)
    return ASSIGNED.sub(rf"\1{MASK}", text)


def mask(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        return {k: mask(v, key if SECRET_KEY.search(key) else str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v, key) for v in value]
    if isinstance(value, str):
        return MASK if value and SECRET_KEY.search(key) else mask_text(value)
    return value


def save(folder: Path, data: bytes) -> None:
    """Called by the recording hook. One file per event, so parallel sessions do not collide."""
    event = json.loads(data.decode("utf-8"))
    if not isinstance(event, dict):
        return
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if sum(1 for _ in folder.glob("*.json")) >= FILES_LIMIT:
        return
    name = re.sub(r"\W", "", str(event.get("hook_event_name", "")))[:40] or "event"
    path = folder / f"{time.time_ns()}-{name}-{uuid.uuid4().hex[:8]}.json"
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        json.dump(mask(event), file, ensure_ascii=False, indent=1)


def snippet(folder: Path, events: list[str]) -> str:
    """The hook to paste into a settings file. Uses args, so no path needs quotes."""
    hook = {"type": "command", "command": sys.executable, "args": ["-P", "-m", "galgori", "save", str(folder)], "timeout": 10}
    return json.dumps({"hooks": {event: [{"hooks": [hook]}] for event in events}}, indent=2, ensure_ascii=False)


def load(folder: Path) -> tuple[list[tuple[str, dict[str, Any]]], list[str]]:
    """Saved events in order, and the names of files that could not be read."""
    events, bad = [], []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else [folder]:
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            value = None
        if isinstance(value, dict) and isinstance(value.get("hook_event_name"), str):
            events.append((path.name, value))
        else:
            bad.append(path.name)
    return events, bad


