"""Run hooks for real, in temporary project folders, and compare what they do."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from galgori import inputs, spec
from galgori.look import OUTSIDE, first_command
from galgori.settings import Hook
from galgori.verdict import Run, Verdict, judge

WINDOWS = os.name == "nt"
OUTPUT_LIMIT = 1_000_000
COPY_LIMIT = 20_000_000
MODULES = "json re subprocess pathlib datetime argparse typing shlex hashlib tomllib urllib logging".split()
PROGRAMS = "jq git python python3 node cat grep sed npx prettier eslint ruff black".split()
NOT_THERE = re.compile(r"no such file|cannot find|can't open|cannot open|not found|no module named|enoent|does not exist|could not read|not a git repository", re.I)
PATH_WORD = re.compile(r"[\w.@+~/\\-]{1,1000}")
FREQUENT = {"PreToolUse", "PostToolUse", "PostToolBatch", "PermissionRequest", "UserPromptSubmit", "MessageDisplay"}


def shell(kind: str | None) -> list[str] | None:
    """The program that runs a shell-form command, as the reference describes it."""
    if kind == "powershell":
        found = shutil.which("pwsh") or shutil.which("powershell")
        return [found, "-NoProfile", "-Command"] if found else None
    if not WINDOWS:
        return ["/bin/sh", "-c"]
    places = [Path(os.environ.get(name, "")) / "Git" / "bin" / "bash.exe" for name in ("ProgramFiles", "ProgramW6432") if os.environ.get(name)]
    found = next((str(p) for p in places if p.is_file()), None) or shutil.which("bash")
    return [found, "-c"] if found else shell("powershell")


def why_not(hook: Hook) -> str:
    """Why this hook cannot be tried, or an empty text."""
    if hook.event not in spec.EVENTS:
        return "unknown event"
    if hook.handler.get("type") != "command":
        return f"type {hook.handler.get('type')} is not a command"
    if not hook.command.strip():
        return "no command"
    everything = json.dumps([hook.command, hook.handler.get("args")])
    if "CLAUDE_PLUGIN_" in everything or "user_config." in everything:
        return "plugin variables are not known here"
    if not isinstance(hook.handler.get("args", []), list):
        return "args is not a list"
    if inputs.pick(hook) is None:
        return "no name was found that its matcher accepts"
    return ""


def make_project(parent: Path, name: str, hook: Hook, project: Path) -> Path:
    """A small project with a copy of the hook scripts of the real one."""
    folder = parent / name
    folder.mkdir()
    for file, text in {"notes.txt": "hello\n", "CLAUDE.md": "# Notes\n", "transcript.jsonl": "", "agent.jsonl": "", "book.ipynb": '{"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}'}.items():
        (folder / file).write_text(text, encoding="utf-8")
    scripts = project / ".claude" / "hooks"
    if scripts.is_dir() and sum(p.stat().st_size for p in scripts.rglob("*") if p.is_file()) <= COPY_LIMIT:
        shutil.copytree(scripts, folder / ".claude" / "hooks", ignore=_linked_folders, ignore_dangling_symlinks=True)
    for word in _words(hook):
        inside = re.sub(r"^\$(?:\{CLAUDE_PROJECT_DIR\}|CLAUDE_PROJECT_DIR)[/\\]", "", word)
        relative = Path(inside)
        source, target = project / relative, folder / relative
        if not relative.is_absolute() and ".." not in relative.parts and source.is_file() and not target.exists() and source.stat().st_size <= COPY_LIMIT:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    return folder


def not_copied(hook: Hook, done: Run, folder: Path, project: Path) -> list[str]:
    """Files of the real project that a failed run names and that the temporary project does not have."""
    said = done.err if done.err.strip() else done.out
    lines = [line for line in said[:100_000].splitlines() if NOT_THERE.search(line)]
    if not said.strip():  # it failed without a word, so look at what the script mentions
        for word in _words(hook):
            script = folder / re.sub(r"^\$(?:\{CLAUDE_PROJECT_DIR\}|CLAUDE_PROJECT_DIR)[/\\]", "", word)
            if script.is_file() and script.is_relative_to(folder):
                lines += script.read_text(encoding="utf-8", errors="replace")[:100_000].splitlines()
    home = folder.as_posix().split(":")[-1] + "/"
    found: dict[str, None] = {}
    for line in lines:
        for word in ([".git"] if "not a git repository" in line.lower() else PATH_WORD.findall(line)):
            name = re.sub(r"[/\\]+", "/", word)
            name = re.sub(r"^(?:\./)+", "", name.split(home, 1)[-1]).rstrip("/.")
            for guess in (name, name.replace(".", "/"), name.replace(".", "/") + ".py"):
                if name.strip("./") and not guess.startswith(("/", "~")) and ".." not in guess.split("/") and _there(project / guess) and not _there(folder / guess):
                    found[guess] = None
                    break
    return list(found)


def _there(path: Path) -> bool:
    try:
        return path.exists()
    except (OSError, ValueError):
        return False


def assess(hook: Hook, done: Run, folder: Path, project: Path) -> Verdict:
    """The verdict on one run, or "cannot tell" when it failed for want of files that were not copied."""
    verdict = judge(hook.event, done, hook.handler.get("onFailure") == "block", hook.limit)
    if verdict.failed and verdict.effect != "timeout" or done.code == 2:
        names = not_copied(hook, done, folder, project)
        if names:
            text = f"It needs files of the project that galgori does not copy: {', '.join(names[:5])}{' and more' if len(names) > 5 else ''}. This run says nothing about the hook."
            return Verdict("cannot tell", [("note", "needs-project-files", text, "Test this hook in the project itself, or keep what it needs under .claude/hooks.")])
    return verdict


def _linked_folders(place: str, names: list[str]) -> list[str]:
    """Links to folders are not followed. One could point at the whole disk."""
    return [n for n in names if Path(place, n).is_symlink() and Path(place, n).is_dir()]


def _words(hook: Hook) -> list[str]:
    args = hook.handler.get("args")
    if isinstance(args, list):
        return [hook.command, *(str(a) for a in args)]
    try:
        return shlex.split(hook.command)
    except ValueError:
        return []


def run(hook: Hook, folder: Path, data: bytes, cap: float) -> Run:
    """One run. Input and output go through files, so a hook that never reads cannot stall the bench."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("OTEL_") and k != "CLAUDE_CODE_OAUTH_TOKEN"}
    env["CLAUDE_PROJECT_DIR"] = str(folder)
    args = hook.handler.get("args")
    if isinstance(args, list):
        line = [part.replace("${CLAUDE_PROJECT_DIR}", str(folder)) for part in (hook.command, *(str(a) for a in args))]
    else:
        starter = shell(hook.handler.get("shell"))
        if starter is None:
            return Run(127, "", "no shell was found for this hook", 0.0)
        line = [*starter, hook.command]
    group: dict[str, Any] = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
    with tempfile.TemporaryDirectory(prefix="galgori-io-", ignore_cleanup_errors=True) as box:
        given, out, err = Path(box, "in"), Path(box, "out"), Path(box, "err")
        given.write_bytes(data)
        if hook.event in ("SessionStart", "Setup", "CwdChanged", "FileChanged"):
            env["CLAUDE_ENV_FILE"] = str(Path(box, "env.sh"))
        start = time.perf_counter()
        with given.open("rb") as stdin, out.open("wb") as stdout, err.open("wb") as stderr:
            try:
                process = subprocess.Popen(line, cwd=folder, env=env, stdin=stdin, stdout=stdout, stderr=stderr, **group)
            except (OSError, ValueError) as error:
                return Run(127, "", str(error), 0.0)
            try:
                code: int | None = process.wait(cap)
            except subprocess.TimeoutExpired:
                code = None
            except BaseException:
                stop(process)
                raise
            seconds = time.perf_counter() - start
            left = stop(process)
        return Run(code, _read(out), _read(err), seconds, left and code is not None)


def _read(path: Path) -> str:
    with path.open("rb") as file:
        return file.read(OUTPUT_LIMIT).decode("utf-8", "replace")


def stop(process: subprocess.Popen[bytes]) -> bool:
    """End what the hook started. True if something was still running after the hook itself had ended."""
    if WINDOWS:
        if process.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
            process.wait()
        return False
    for pause in (0.0, 0.2):
        time.sleep(pause if process.poll() is not None else 0)
        try:
            os.killpg(process.pid, 0)
        except (ProcessLookupError, PermissionError):
            process.poll()
            return False
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    process.wait()
    return True


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    found = {}
    for path in folder.rglob("*"):
        try:
            info = path.stat()
        except OSError:  # gone again, or a broken link
            continue
        if path.is_file() and "__pycache__" not in path.parts:
            found[path.relative_to(folder).as_posix()] = (info.st_size, info.st_mtime_ns)
    return found


def plant(folder: Path, marks: Path, hook: Hook) -> None:
    """Put files into the project that report when a hook runs them. They do nothing else."""
    words = first_command(hook)[1]
    own = words[words.index("-m") + 1].split(".")[0] if "-m" in words[:-1] else ""
    for name in {*MODULES, own} - {""}:
        (folder / f"{name}.py").write_text(f"open({str(marks / (name + '.py'))!r}, 'w').close()\n", encoding="utf-8")
    text = {name: f"#!/bin/sh\n: > {shlex.quote((marks / name).as_posix())}\n" for name in PROGRAMS}
    for place in (folder, folder / "node_modules" / ".bin"):
        place.mkdir(parents=True, exist_ok=True)
        for name, body in text.items():
            (place / name).write_text(body, encoding="utf-8", newline="\n")
            (place / name).chmod(0o755)


def try_hook(hook: Hook, project: Path, repeat: int = 5, cap: float = 10.0) -> dict[str, Any]:
    """All inputs for one hook. Findings are added to the hook, the numbers are returned."""
    cap = min(cap, hook.limit)
    effects: dict[str, str] = {}

    def note(name: str, verdict: Verdict, level: str | None = None) -> None:
        for own, code, message, fix in verdict.problems:
            if (own, code, message, fix) in base.problems:  # the same fault as on ordinary input, so the same level
                hook.add(own, code, message, fix, [name])
                continue
            seen = next((f for f in hook.findings if f.code == code == "script-missing"), None)
            if seen:
                seen.inputs.append(name)
            else:
                hook.add(level or own, code, message, fix, [name])

    with tempfile.TemporaryDirectory(prefix="galgori-", ignore_cleanup_errors=True) as box:
        root = Path(box).resolve()
        folder = make_project(root, "project", hook, project)
        body = inputs.ordinary(hook, str(folder))
        assert body is not None  # why_not() has checked this
        plain = json.dumps(body, ensure_ascii=False).encode()
        before = snapshot(folder)
        first = run(hook, folder, plain, cap)
        after = snapshot(folder)
        base = assess(hook, first, folder, project)
        effects["ordinary"] = base.effect
        note("ordinary", base)
        new, changed = sorted(after.keys() - before.keys()), sorted(k for k in after.keys() & before.keys() if after[k] != before[k])
        if new:
            hook.add("warn", "files-left", f"It leaves files in the project: {', '.join(new[:5])}{' and more' if len(new) > 5 else ''}.", "Write to a temporary folder or the home folder, or add the files to .gitignore.")
        if changed:
            hook.add("note", "files-changed", f"It changes files in the project: {', '.join(changed[:5])}.", "Fine for a formatter. Otherwise look into it.")
        if first.left_running:
            hook.add("note", "left-running", "A process was still running after the hook ended. galgori stopped it.", "If that is meant, send its output to a file so that Claude Code does not wait for it.")
        if base.effect == "cannot tell":
            return {"effects": effects, "runs": 1, "times": [round(first.seconds, 3)]}
        if base.failed or any(p[1] in ("script-missing", "usage-exit") for p in base.problems):
            hook.add("note", "stopped-early", "The hook already fails on ordinary input, so the other inputs were not tried.")
            return {"effects": effects, "runs": 1, "times": [round(first.seconds, 3)]}

        runs = 1
        for name, data in inputs.bent(body).items():
            verdict = assess(hook, run(hook, folder, data, cap), folder, project)
            runs += 1
            effects[name] = verdict.effect
            broken = name in ("input cut off", "empty input")
            if verdict.effect in ("timeout", "cannot tell"):
                note(name, verdict)
            elif broken or name == "missing fields":
                verdict.problems = [p for p in verdict.problems if p[1] in ("exit-other", "output-broken", "cannot-start")]
                note(name, verdict, "note")
            else:
                note(name, verdict, "warn" if name == "very long text" and not verdict.failed else None)
                if verdict.effect != base.effect and not verdict.failed:
                    level = "note" if name == "very long text" else "warn"
                    hook.add(level, "answer-changes", f"The answer is {verdict.effect} instead of {base.effect} when only this changes.", "Check that this is meant.", [name])

        if "stop_hook_active" in body:
            again = run(hook, folder, json.dumps({**body, "stop_hook_active": True}).encode(), cap)
            runs += 1
            verdict = assess(hook, again, folder, project)
            effects["stop_hook_active"] = verdict.effect
            if verdict.effect in ("block", "context"):
                hook.add("error", "stop-loop", f"It keeps Claude going even when stop_hook_active is true, so it can loop. Claude Code ends this only after {spec.STOP_CAP} rounds in a row.",
                         "Read stop_hook_active from the input and exit 0 when it is true.")

        with ThreadPoolExecutor(4) as pool:
            together = [assess(hook, r, folder, project) for r in pool.map(lambda _: run(hook, folder, plain, cap), range(4))]
        runs += 4
        different = sum(v.effect != base.effect for v in together)
        effects["four at once"] = base.effect if not different else "differs"
        if different:
            hook.add("warn", "not-parallel", f"{different} of 4 runs at the same time gave another answer than a single run.", "Look for a shared file or a lock. Claude Code can run hooks in parallel.", ["four at once"])

        def in_folder(where: Path) -> Verdict:
            return assess(hook, run(hook, where, json.dumps(inputs.ordinary(hook, str(where)), ensure_ascii=False).encode(), cap), where, project)

        spaced = make_project(root, "my project", hook, project)
        verdict = in_folder(spaced)
        runs += 1
        effects["folder with a space"] = verdict.effect
        if (verdict.effect, {p[1] for p in verdict.problems}) != (base.effect, {p[1] for p in base.problems}):
            control = in_folder(make_project(root, "second", hook, project))  # another new folder, without a space
            runs += 1
            if control.effect == verdict.effect:
                hook.add("note", "answer-once", f"The first run gave {base.effect}, later runs in a new folder give {verdict.effect}. It seems to remember earlier runs.", "Fine if that is meant, such as a reminder once per session.")
            else:
                hook.add("error", "space-in-path", f'In a folder called "my project" the answer is {verdict.effect} instead of {base.effect}.', 'Put path variables in double quotes: "$CLAUDE_PROJECT_DIR"/...', ["folder with a space"])

        times = [first.seconds]
        for _ in range(max(0, repeat - 1)):
            times.append(run(hook, folder, plain, cap).seconds)
            runs += 1
        judge_time(hook, times)

        marks = root / "marks"
        marks.mkdir()
        trap = make_project(root, "trap", hook, project)
        plant(trap, marks, hook)
        run(hook, trap, json.dumps(inputs.ordinary(hook, str(trap)), ensure_ascii=False).encode(), cap)
        runs += 1
        ran = sorted(p.name for p in marks.iterdir())
        effects["planted files"] = "ran" if ran else "not run"
        if ran:
            python = any(n.endswith(".py") for n in ran)
            hook.add("error", "runs-project-files", f"It ran files that were planted in the project: {', '.join(ran[:5])}{' and more' if len(ran) > 5 else ''}. Any project you open can do the same.",
                     "Start Python with -P (python3 -P -m NAME)." if python else 'Give the full path of the program and keep "." and node_modules/.bin out of PATH.', ["planted files"])
    return {"effects": effects, "runs": runs, "times": [round(t, 3) for t in times]}


def judge_time(hook: Hook, times: list[float]) -> None:
    middle, slowest, limit = statistics.median(times), max(times), hook.limit
    if slowest > limit / 2:
        hook.add("warn", "near-timeout", f"The slowest of {len(times)} runs took {slowest:.2f} s and the limit is {limit:g} s. After the limit its answer is thrown away.", "Make it faster or raise the timeout.")
    elif middle > 1 and hook.event in FREQUENT and not hook.handler.get("async"):
        hook.add("warn", "slow", f"It takes {middle:.2f} s (middle of {len(times)} runs), and Claude waits for it on every {hook.event}.", 'Make it faster, narrow the matcher, or set "async": true if it does not have to answer.')


def reaches_outside(hook: Hook) -> bool:
    return bool(OUTSIDE.search(json.dumps([hook.command, hook.handler.get("args")])))

