"""Checks that only read. Nothing is run here."""

from __future__ import annotations

import difflib
import os
import re
import shlex
import shutil
from pathlib import Path

from galgori import spec
from galgori.settings import Hook, compile_matcher, split_matcher

BUILTINS = set("alias bg break case cd command continue declare echo eval exec exit export false for function if local printf pwd read return set shift "
               "source test time times trap true type ulimit umask unset until wait while [ [[ ( { ! . :".split())
INTERPRETER = re.compile(r"(?:python(?:3(?:\.\d+)?)?|py|node|deno|bun|bash|sh|zsh|dash|ruby|perl|php|pwsh|powershell)(?:\.exe)?", re.I)
PYTHON = re.compile(r"(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?", re.I)
SCRIPT = re.compile(r"\.(?:py|js|mjs|cjs|ts|sh|bash|zsh|rb|pl|php|ps1)$", re.I)
ASSIGN = re.compile(r"[A-Za-z_]\w{0,200}=")
PLACEHOLDER = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
OUTSIDE = re.compile(r"\b(?:curl|wget|osascript|notify-send|terminal-notifier|ssh|scp|rsync|gh|say|afplay|paplay|slack|mail|sendmail|ntfy)\b|https?://|git\s+push", re.I)


def check(hook: Hook, project: Path) -> None:
    event = spec.EVENTS.get(hook.event)
    if event is None:
        near = difflib.get_close_matches(hook.event, spec.EVENTS, 1, 0.6) or [e for e in spec.EVENTS if e.lower() == hook.event.lower()]
        hook.add("error", "unknown-event", f'"{hook.event}" is not an event in the documentation of {spec.DOCS_DATE}, so this hook never runs.',
                 f'Did you mean "{near[0]}"?' if near else f"The events are listed at {spec.DOCS}")
    else:
        check_matcher(hook, event)
    check_fields(hook)
    if hook.handler.get("type") == "command":
        check_command(hook, project)


def check_matcher(hook: Hook, event: spec.Event) -> None:
    matcher, known = hook.matcher, event.matcher
    if known == "none":
        if matcher not in ("", "*"):
            hook.add("warn", "matcher-ignored", f'{hook.event} has no matcher. "{matcher}" is ignored and the hook runs every time.', "Remove the matcher and test the condition inside the hook.")
        return
    names = split_matcher(hook.event, matcher)
    values = spec.TOOLS if known == "tool" else known
    if names is None:
        if hook.event == "FileChanged":
            if re.search(r"[\\^$*+?()\[\]{}]", matcher):
                hook.add("warn", "matcher-file-pattern", f'FileChanged watches files literally named "{matcher}". Patterns do not work there.', 'List the file names, such as ".envrc|.env".')
            return
        try:
            pattern = compile_matcher(matcher)
        except re.error as error:
            hook.add("error", "matcher-invalid", f'The matcher "{matcher}" is not a regular expression that can be read: {error}.', 'To match everything use "*" alone. In a pattern, "any text" is ".*".')
            return
        if values is None:
            return
        hits = [v for v in values if pattern.search(v)]
        if not hits and not (known == "tool" and "mcp" in matcher):
            hook.add("warn", "matcher-never", f'The matcher "{matcher}" matches none of the documented names, so the hook probably never runs.', _near(matcher, values))
        extra = [v for v in hits if not pattern.match(v)]
        if extra:
            hook.add("warn", "matcher-too-wide", f'The matcher "{matcher}" is a pattern that may match anywhere in a name. It also matches {_some(extra)}.', f'Write "^(?:{matcher})$" for whole names only.')
        return
    if values is None:
        return
    for name in names:
        if name in values:
            continue
        if known == "tool" and name.startswith("mcp__"):
            if name.count("__") < 2 or name.endswith("__"):
                server = name.rstrip("_")
                hook.add("error", "matcher-never", f'"{name}" is compared as a whole name and no tool is called that, so the hook never runs for this server.', f'Write "{server}__.*" for every tool of the server.')
            continue
        hook.add("warn", "matcher-never", f'"{name}" is not a name in the documentation of {spec.DOCS_DATE}. Unless something you installed has that name, this part never matches.', _near(name, values))


def _near(name: str, values: tuple[str, ...] | list[str]) -> str:
    same = [v for v in values if v.lower() == name.lower()]
    near = same or difflib.get_close_matches(name, values, 1, 0.6)
    return f'Did you mean "{near[0]}"? Case matters.' if near else "Check the name in the documentation."


def _some(names: list[str]) -> str:
    return ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")


def check_fields(hook: Hook) -> None:
    kind, handler = hook.handler.get("type"), hook.handler
    if not isinstance(kind, str) or kind not in spec.HANDLER_TYPES:
        hook.add("error", "handler-type", f'The type is {kind!r}. It must be one of {", ".join(sorted(spec.HANDLER_TYPES))}.', 'For a program use "type": "command".')
    if "if" in handler and hook.event in spec.EVENTS and hook.event not in spec.IF_EVENTS:
        hook.add("error", "if-never", f'A hook with "if" does not run on {hook.event}. The field works on tool events only.', 'Remove "if" and test the condition inside the hook.')
    timeout = handler.get("timeout")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
        hook.add("error", "timeout-value", f"The timeout is {timeout!r}. It must be a number of seconds above 0.")
    elif timeout is not None and timeout > 3600:
        hook.add("warn", "timeout-unit", f"The timeout is {timeout:g} seconds, which is {timeout / 3600:.1f} hours. It is counted in seconds, not milliseconds.", f"If you meant milliseconds, write {timeout / 1000:g}.")
    if handler.get("once"):
        hook.add("note", "once-ignored", '"once" is ignored in settings files. It works in skill frontmatter only.')
    if handler.get("async") and hook.event in spec.EVENTS and spec.EVENTS[hook.event].can_block:
        hook.add("note", "async-cannot-block", f"This hook runs in the background, so it cannot stop anything on {hook.event}.", 'Remove "async" if it is meant to block.')


def without_comments(command: str) -> str:
    """The command without lines that are only a comment. An apostrophe in a comment is not a quote."""
    return re.sub(r"(?m)^[ \t]*#.*$", "", command).strip()


def tokens(command: str) -> list[str] | None:
    """Words of a shell line, with operators as words of their own. None if quotes do not close."""
    try:
        lexer = shlex.shlex(without_comments(command).replace("\n", " ; "), posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        return list(lexer)
    except ValueError:
        return None


def first_command(hook: Hook) -> tuple[list[str], list[str]]:
    """Leading assignments and the words of the first simple command. No words if it cannot be told which program that is."""
    args = hook.handler.get("args")
    if isinstance(args, list):
        return [], [hook.command, *(str(a) for a in args)]
    words = tokens(hook.command) or []
    before: list[str] = []
    while words and (ASSIGN.match(words[0]) or os.path.basename(words[0]) == "env"):
        before.append(words.pop(0))
    if before and os.path.basename(before[-1]) == "env" and words and words[0].startswith("-"):
        return before, []  # options of env, some of which take a value
    end = next((i for i, w in enumerate(words) if w and set(w) <= set("|&;()<>")), len(words))
    if end < len(words) and words[end].startswith("()"):
        return before, []  # a shell function is defined here
    return before, words[:end]


def expand(text: str, project: Path) -> str | None:
    """Fill in the variables whose value is certain. None if another one is left."""
    known = {"CLAUDE_PROJECT_DIR": str(project), "HOME": str(Path.home())}
    unknown = False

    def fill(found: re.Match[str]) -> str:
        nonlocal unknown
        name = found[1] or found[2]
        unknown = unknown or name not in known
        return known.get(name, "")

    text = PLACEHOLDER.sub(fill, text)
    return None if unknown or "$" in text or "`" in text else (str(Path.home()) + text[1:] if text.startswith("~/") else text)


def is_path(word: str) -> bool:
    return "/" in word or (os.name == "nt" and "\\" in word)


def check_command(hook: Hook, project: Path) -> None:
    command, args = hook.handler.get("command"), hook.handler.get("args")
    if not isinstance(command, str) or not command.strip():
        hook.add("error", "command-missing", 'There is no "command" to run.')
        return
    if args is None and hook.handler.get("shell") == "powershell":
        return  # the checks below read the line as sh does
    if args is None:
        if tokens(command) is None:
            if "#" in command or "<<" in command:
                return  # the open quote may be in a comment or in the text of a here-document
            hook.add("error", "command-quotes", "A quote in the command is never closed, so the shell cannot read it.")
            return
        if unquoted_placeholder(without_comments(command)):
            hook.add("warn", "path-unquoted", "A path variable is not in double quotes. The hook breaks in a folder with a space in its name.",
                     'Write "\\"$CLAUDE_PROJECT_DIR\\"/..." or move the path into "args", which needs no quotes.')
    elif not is_path(command) and re.search(r"\s", command):
        hook.add("error", "command-not-found", f'With "args", "{command}" is taken as the name of one program.', 'Move the extra words into "args".')
        return
    elif re.search(r"\$CLAUDE_", " ".join([command, *map(str, args if isinstance(args, list) else [])])):
        hook.add("warn", "placeholder-braces", 'With "args" there is no shell, and only the form with braces is filled in.', "Write ${CLAUDE_PROJECT_DIR} with braces.")
    before, words = first_command(hook)
    if not words or words[0] in BUILTINS:
        return
    program = expand(words[0], project)
    if program is None:
        return
    base = re.split(r"[/\\]", program)[-1]
    if not exists(program, project):
        whole = expand(" ".join(words), project)
        parts = whole.split(" ") if whole and args is None else []
        spaced = next((" ".join(parts[:n]) for n in range(len(parts), 1, -1) if is_path(parts[0]) and (project / " ".join(parts[:n])).is_file()), None)
        if spaced:
            hook.add("error", "path-spaces", f"The path {spaced} has a space and no quotes, so the shell looks for {program}.", "Put the path in double quotes.")
        else:
            hook.add("error", "command-not-found", f"{program} does not exist or is not on PATH here. The hook fails each time and stops nothing.", "Fix the path or install the program.")
        return
    if is_path(program) and os.name != "nt" and not os.access(project / program, os.X_OK):
        hook.add("error", "not-executable", f"{program} is not executable, so the shell refuses to start it.", f"Run chmod +x on it, or start it through its interpreter, such as bash {words[0]}.")
    if is_path(program) and not Path(program).is_absolute():
        hook.add("warn", "path-relative", f"{program} is looked up in the current folder, which changes when Claude uses cd.", 'Start the path with "$CLAUDE_PROJECT_DIR"/.')
    if PYTHON.fullmatch(base):
        check_python(hook, before, words[1:])
    if INTERPRETER.fullmatch(base):
        script = next((w for w in words[1:] if not w.startswith("-")), "")
        path = expand(script, project)
        if path and SCRIPT.search(path) and not {"-m", "-c", "-e"} & set(words[1 : words.index(script)]):
            if not (project / path).is_file():
                extra = " Python then exits with 2, which counts as a block." if PYTHON.fullmatch(base) else ""
                hook.add("error", "script-missing", f"The script {path} does not exist.{extra}", "Fix the path.")
            elif not Path(path).is_absolute():
                hook.add("warn", "path-relative", f"{path} is looked up in the current folder, which changes when Claude uses cd.", 'Start the path with "$CLAUDE_PROJECT_DIR"/.')


def exists(program: str, project: Path) -> bool:
    return (project / program).is_file() if is_path(program) else shutil.which(program) is not None


def check_python(hook: Hook, before: list[str], words: list[str]) -> None:
    if any(w.startswith("PYTHONSAFEPATH=") and len(w) > 15 for w in before):
        return
    rest = iter(words)
    for word in rest:
        if not word.startswith("-") or word.startswith("--"):
            return
        takes_value = re.search(r"[mcWX]", word)
        letters = word[: takes_value.start()] if takes_value else word
        if "P" in letters or "I" in letters:
            return
        if takes_value and takes_value[0] in "mc":
            hook.add("warn", "python-imports-project", "Python started with -m or -c imports from the current folder first. A project that contains a file such as json.py gets it run by this hook.",
                     'Add -P, as in "python3 -P -m NAME" (Python 3.11 or later).')
            return
        if takes_value and word.endswith(takes_value[0]):
            next(rest, None)


def unquoted_placeholder(command: str) -> bool:
    quote = ""
    index = 0
    while index < len(command):
        char = command[index]
        if char == "\\" and quote != "'":
            index += 2
            continue
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "$" and re.match(r"\$\{?CLAUDE_(?:PROJECT_DIR|PLUGIN_ROOT|PLUGIN_DATA)\b", command[index:index + 24]):
            return True
        index += 1
    return False
