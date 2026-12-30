"""Command line: look, try, record, replay."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import textwrap
from dataclasses import asdict
from pathlib import Path
from typing import Any

from galgori import __version__, bench, record, spec
from galgori.look import check
from galgori.settings import Finding, Hook, default_files, matches, read

LEVELS = ("error", "warn", "note")
WARNING = (
    "Trying a hook really runs it, many times, with your account. The temporary project folder is only where it starts, not a sandbox. The hook can still read, change and delete "
    "your home folder and, through full paths, the real project. It can use the network, send messages, start programs and read the secrets in your environment variables."
)


def parser() -> argparse.ArgumentParser:
    main = argparse.ArgumentParser(prog="galgori", description="A test bench for Claude Code hooks. It never writes to a settings file.")
    main.add_argument("--version", action="version", version=__version__)
    sub = main.add_subparsers(dest="action", required=True)
    source = argparse.ArgumentParser(add_help=False)
    source.add_argument("--settings", action="append", type=Path, metavar="FILE", help="settings file to read, can be repeated (default: user, project and local settings)")
    source.add_argument("--command", metavar="LINE", help="check this command instead of a settings file, needs --event")
    source.add_argument("--event", help="with --command: the event of the hook. Otherwise: only hooks of this event")
    source.add_argument("--matcher", default="", help="with --command: the matcher of the hook")
    source.add_argument("--project", type=Path, help="project folder (default: the one the settings file belongs to, or this folder)")
    source.add_argument("--json", action="store_true", help="print JSON")
    source.add_argument("--fail-on", choices=LEVELS, default="error", help="lowest level that makes the exit code 1 (default: error)")
    running = argparse.ArgumentParser(add_help=False)
    running.add_argument("--yes-run", action="store_true", help="agree that the hooks are really run")
    running.add_argument("--skip", action="append", default=[], metavar="TEXT", help="do not run hooks whose command contains this text, can be repeated")
    running.add_argument("--max-seconds", type=float, default=10.0, help="stop a single run after this time (default: 10)")
    sub.add_parser("look", parents=[source], help="read the hooks and run nothing")
    trying = sub.add_parser("try", parents=[source, running], help="run each hook with made-up events")
    trying.add_argument("--repeat", type=int, default=5, help="runs for the time measurement (default: 5)")
    again = sub.add_parser("replay", parents=[source, running], help="run hooks with recorded events")
    again.add_argument("events", type=Path, help="folder with recorded events, or one file")
    rec = sub.add_parser("record", help="print a hook that saves real events with secrets masked")
    rec.add_argument("--out", type=Path, default=Path.home() / ".galgori" / "events", help="folder for the events (default: ~/.galgori/events)")
    rec.add_argument("--event", action="append", choices=sorted(spec.EVENTS), help="event to record, can be repeated (default: PreToolUse, PostToolUse, UserPromptSubmit, Stop)")
    saving = sub.add_parser("save", help="used by the recording hook: save the event on stdin")
    saving.add_argument("out", type=Path)
    return main


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    if args.action == "save":
        try:
            record.save(args.out, sys.stdin.buffer.read())
        except Exception:  # a recorder must never get in the way of the session
            return 0
        return 0
    if args.action == "record":
        print(record.snippet(args.out.expanduser().absolute(), args.event or ["PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop"]))
        print("\nPaste this into .claude/settings.local.json yourself. galgori does not change settings.", file=sys.stderr)
        print("Masking finds common kinds of secrets, not all. The files keep prompts, commands and file contents. Do not share them unread.", file=sys.stderr)
        return 0
    try:
        hooks, problems = collect(args)
        if args.action == "look":
            return report(args, hooks, problems, {})
        if args.max_seconds <= 0 or getattr(args, "repeat", 1) < 1:
            raise Problem("--max-seconds must be above 0 and --repeat at least 1.")
        return run_hooks(args, hooks, problems)
    except Problem as error:
        print(f"galgori: {error}", file=sys.stderr)
        return 2


class Problem(Exception):
    """Something the user has to fix before galgori can work."""


def collect(args: argparse.Namespace) -> tuple[list[Hook], list[Finding]]:
    if args.project is None:
        folders = {f.expanduser().resolve().parent for f in args.settings or []}
        owner = folders.pop() if len(folders) == 1 else None
        args.project = owner.parent if owner and owner.name == ".claude" and owner.parent != Path.home().resolve() else Path.cwd()
    args.project = args.project.expanduser().resolve()
    if not args.project.is_dir():
        raise Problem(f"{args.project} is not a folder.")
    if args.command is not None:
        if args.settings:
            raise Problem("Use --command or --settings, not both.")
        if args.event not in spec.EVENTS:
            raise Problem(f"--command needs --event with one of: {', '.join(spec.EVENTS)}")
        hooks, problems = [Hook(args.event, {"type": "command", "command": args.command}, args.matcher)], []
    else:
        if args.matcher:
            raise Problem("--matcher only works together with --command.")
        files = args.settings or default_files(args.project)
        missing = [str(f) for f in files if not f.is_file()]
        if missing:
            raise Problem(f"No such file: {', '.join(missing)}")
        if not files:
            raise Problem("No settings file was found. Name one with --settings, or a command with --command.")
        hooks, problems = [], []
        for file in files:
            more, wrong = read(file)
            hooks += more
            problems += wrong
        if args.event:
            hooks = [h for h in hooks if h.event == args.event]
    for hook in hooks:
        check(hook, args.project)
    return hooks, problems


def run_hooks(args: argparse.Namespace, hooks: list[Hook], problems: list[Finding]) -> int:
    results: dict[int, dict[str, Any]] = {}
    chosen = []
    for index, hook in enumerate(hooks):
        reason = next((f'skipped by --skip "{t}"' for t in args.skip if t.lower() in hook.shown.lower() or t.lower() in hook.command.lower()), "") or bench.why_not(hook)
        if reason:
            results[index] = {"skipped": reason}
        else:
            chosen.append(index)
    if chosen or not args.yes_run:
        print(WARNING, file=sys.stderr)
        if args.action == "replay":
            print("Recorded events hold the real paths of your files. A hook that formats or deletes the file in the event does it to the real file.", file=sys.stderr)
    if not args.yes_run:
        print(f"\nThese {len(chosen)} hooks would run:", file=sys.stderr)
        for index in chosen:
            hint = "  (may reach outside, leave out with --skip)" if bench.reaches_outside(hooks[index]) else ""
            print(f"- {hooks[index].event}: {hooks[index].shown}{hint}", file=sys.stderr)
        print("\nNothing was run. Add --yes-run to run them.", file=sys.stderr)
        return 2
    if args.action == "try":
        for index in chosen:
            print(f"running {hooks[index].event}: {hooks[index].shown}", file=sys.stderr)
            results[index] = bench.try_hook(hooks[index], args.project, args.repeat, args.max_seconds)
        return report(args, hooks, problems, results)
    if not args.events.exists():
        raise Problem(f"No such file or folder: {args.events}")
    events, bad = record.load(args.events)
    problems += [Finding("warn", "event-unreadable", f"{name} is not a recorded event.") for name in bad]
    if not events:
        raise Problem(f"No recorded events in {args.events}")
    for index in chosen:
        results[index] = replay(hooks[index], events, args.project, args.max_seconds)
    return report(args, hooks, problems, results)


def replay(hook: Hook, events: list[tuple[str, dict[str, Any]]], project: Path, cap: float) -> dict[str, Any]:
    effects: dict[str, str] = {}
    times: list[float] = []
    field = spec.MATCHED_FIELD.get(hook.event)
    with tempfile.TemporaryDirectory(prefix="galgori-", ignore_cleanup_errors=True) as box:
        folder = bench.make_project(Path(box).resolve(), "project", hook, project)
        for name, event in events:
            value = str(event.get(field, "")) if field else ""
            value = Path(value).name if hook.event == "FileChanged" else value
            if event["hook_event_name"] != hook.event or not matches(hook.event, hook.matcher, value):
                continue
            done = bench.run(hook, folder, json.dumps({**event, "cwd": str(folder)}, ensure_ascii=False).encode(), min(cap, hook.limit))
            verdict = bench.assess(hook, done, folder, project)
            effects[name] = verdict.effect
            times.append(round(done.seconds, 3))
            for level, code, message, fix in verdict.problems:
                hook.add(level, code, message, fix, [name])
    if not effects:
        return {"skipped": "no recorded event fits its event and matcher"}
    return {"effects": effects, "runs": len(effects), "times": times}


def report(args: argparse.Namespace, hooks: list[Hook], problems: list[Finding], results: dict[int, dict[str, Any]]) -> int:
    everything = problems + [f for h in hooks for f in h.findings]
    counts = {level: sum(f.level == level for f in everything) for level in LEVELS}
    code = int(any(f.level in LEVELS[: LEVELS.index(args.fail_on) + 1] for f in everything))
    if args.json:
        listed = [{"event": h.event, "matcher": h.matcher, "command": h.shown, "source": h.source, "findings": [asdict(f) for f in h.findings], **({"run": results[i]} if i in results else {})}
                  for i, h in enumerate(hooks)]
        print(json.dumps({"version": __version__, "docs": spec.DOCS, "docs_date": spec.DOCS_DATE, "ran": args.action != "look", "counts": counts,
                          "problems": [asdict(f) for f in problems], "hooks": listed}, ensure_ascii=False, indent=2))
        return code
    for finding in problems:
        show(finding, "")
    for index, hook in enumerate(hooks):
        print(f"\n{hook.event}{f' [{hook.matcher}]' if hook.matcher else ''}: {hook.shown}")
        result = results.get(index, {})
        if "skipped" in result:
            print(f"  not run: {result['skipped']}")
        elif result:
            print(f"  {result['runs']} runs, middle {statistics.median(result['times']):.2f} s, slowest {max(result['times']):.2f} s, limit {hook.limit:g} s")
            groups: dict[str, list[str]] = {}
            for name, effect in result["effects"].items():
                groups.setdefault(effect, []).append(name)
            for effect, names in groups.items():
                show_wrapped(f"{effect}: {', '.join(names[:12])}{f' and {len(names) - 12} more' if len(names) > 12 else ''}", "  ")
        for finding in sorted(hook.findings, key=lambda f: LEVELS.index(f.level)):
            show(finding, "  ")
        if not hook.findings:
            print("  nothing found")
        seen = set(result.get("effects", {}).values())
        if "nothing" in seen <= {"nothing", "not run", "fail"} and spec.EVENTS[hook.event].can_block:
            print("  It never blocked here. If it is a guard, replay an event that it should stop.")
    ran = sum("runs" in r for r in results.values())
    unknown = sum("cannot tell" in r.get("effects", {}).values() for r in results.values())
    last = "Nothing was run." if args.action == "look" else f"{ran} hooks were run." + (f" Cannot tell for {unknown}." if unknown else "")
    print(f"\n{len(hooks)} hooks, {counts['error']} errors, {counts['warn']} warnings, {counts['note']} notes. {last}")
    return code


def show(finding: Finding, indent: str) -> None:
    where = f" (input: {', '.join(finding.inputs[:6])}{' and more' if len(finding.inputs) > 6 else ''})" if finding.inputs else ""
    show_wrapped(f"{finding.level} {finding.code}: {finding.message}{where}", indent)
    if finding.fix:
        show_wrapped(f"fix: {finding.fix}", indent + "  ")


def show_wrapped(text: str, indent: str) -> None:
    print(textwrap.fill(text, 110, initial_indent=indent, subsequent_indent=indent + "  ", break_long_words=False, break_on_hyphens=False))
