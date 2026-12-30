# galgori

A test bench for Claude Code hooks. It finds hooks that never fire, block by accident, loop, stall or fail silently.

A hook that fails usually looks the same as a hook that agrees. Exit code 1 does not block, a log line in front of the JSON makes Claude Code drop the decision, and a matcher like `mcp__github` matches no tool at all ([hooks reference](https://code.claude.com/docs/en/hooks.md), read on 2026-12-30). You find out in the middle of work, or not at all.

Galgori is Korean for a hook.

[한국어 안내](https://github.com/hyeonjoong/galgori/blob/main/README.ko.md) | [Design notes (Korean)](https://github.com/hyeonjoong/galgori/blob/main/docs/planning.ko.md)

```text
PreToolUse [Bash]: python3 -m json.tool --compact > /dev/null
  15 runs, middle 0.19 s, slowest 0.19 s, limit 600 s
  nothing: ordinary, korean and emoji, very long text, missing fields, unknown fields, four at once, folder
    with a space
  fail: input cut off, empty input
  ran: planted files
  error runs-project-files: It ran files that were planted in the project: json.py. Any project you open can
    do the same. (input: planted files)
    fix: Start Python with -P (python3 -P -m NAME).

Stop [Bash]: python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/bad_loop.py
  error stop-loop: It keeps Claude going even when stop_hook_active is true, so it can loop. Claude Code ends
    this only after 8 rounds in a row.
    fix: Read stop_hook_active from the input and exit 0 when it is true.
```

This is shortened output for the hooks in `examples/`.

## Start

```bash
pip install git+https://github.com/hyeonjoong/galgori
```

Read your hooks and run nothing:

```bash
galgori look
```

See which hooks would run, then run them:

```bash
galgori try
galgori try --yes-run --skip notify --skip slack
```

Trying a hook really runs it, about 17 times, with your account. It starts in a temporary project folder, but that folder is not a sandbox. The hook can still:

- read, change and delete files in your home folder and, through full paths, in the real project
- use the network, send messages and start programs
- read every environment variable of your shell, with the secrets in them

The same warning is printed before anything runs. Leave out hooks that reach outside with `--skip TEXT`, which looks for the text in the command. Without `--yes-run` nothing runs.

Check one command before it goes into a settings file:

```bash
galgori try --yes-run --event PreToolUse --matcher Bash --command 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/guard.py'
```

By default galgori reads the user, project and local settings files. `--settings FILE` names others. It never writes to them.

## What it checks

`look` reads the settings:

- event names that do not exist, matchers that match nothing, matchers that match more than meant (`Edit.*` also matches `NotebookEdit`), matchers on events that ignore them
- programs and scripts that do not exist or are not executable, relative paths, path variables without quotes
- `python -m NAME` without `-P`, which lets a project folder supply its own `json.py`
- timeouts that look like milliseconds, `if` on events where it stops the hook from running

`try` sends events in the documented form to each command hook, in a temporary project that has a copy of `.claude/hooks`:

| input | question |
|---|---|
| ordinary, five times | what does it answer, how long does it take against its limit, which files does it leave behind |
| Korean and emoji, 200,000 characters, unknown fields | does the answer stay the same |
| missing fields, input cut off, empty input | does it hang or crash |
| four at once | does it cope with a second copy of itself |
| a folder called "my project" | are the paths quoted |
| `stop_hook_active: true` (Stop, SubagentStop) | does it let Claude stop |
| planted `json.py`, `git`, `jq` and others in the project | does it run them |

Each answer is judged by the rules for that event: what the exit code means there, whether the JSON can be read, and whether its fields are allowed. The words in the report are what Claude Code would do: `nothing`, `context` (Claude is told something), `block`, `allow`, `ask`, `stop`, `other` (an effect of that event alone, such as a new worktree), `fail` (the hook has no say) and `timeout`.

`cannot tell` means that the hook failed because it wants files of your project that are not in the temporary one. That is a note and not an error.

A guard that only answers to certain commands stays silent on these inputs, whether it works or not. Give it an event that it should stop, in a file such as `event.json`:

```json
{"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "rm -rf build"}}
```

```bash
galgori replay event.json --yes-run --event PreToolUse
```

## Real events

```bash
galgori record
```

This prints a hook to paste into `.claude/settings.local.json`. It saves up to 500 events to `~/.galgori/events` with common kinds of secrets masked. On macOS and Linux only your account can read the files. Then:

```bash
galgori replay ~/.galgori/events --yes-run
```

The files still hold prompts, commands and file contents, and masking misses secrets it does not recognize. Read them before you share them. They also hold the real paths of your files, so replaying an event to a hook that formats or deletes the named file does it to the real file.

## In CI

`--json` prints everything as JSON. The exit code is 0 without errors, 1 with errors (`--fail-on warn` or `--fail-on note` is stricter) and 2 when galgori could not do what was asked.

```bash
galgori look --settings .claude/settings.json --fail-on warn
```

## What was tested

- 17 invented hooks in `examples/`: 3 good ones and 14 with known faults. The first run found the planted fault in all 14 and reported nothing for the 3 good ones. The same author wrote the hooks and the checks, so this shows that the checks work and not how often they are right on your hooks.
- 23 other invented hooks in sh, Python and Node, written by a reviewer from the reference before reading the checks. First run: the 10 correct hooks got no error, but 3 of them got a warning for crashing when `tool_input` is missing. Of the 10 faulty ones 9 were reported for the right fault. The missed one ended with 1 instead of 2, but only for `rm -rf`, which no input contains. The 3 hooks that need other project files were wrongly called broken. After that the warning became a note, `cannot tell` was added, and the report now says when a hook never blocked. The missed one is still missed by `try` and needs `replay`.
- Ten more invented hooks (5 correct, 5 faulty) in sh, Python and Node, written before the code of 0.1.0 was read. First run: nothing was reported for the 5 correct ones and all 5 faults were pointed at, one of them (a background program that keeps the output open) only as a note. One fault was counted twice. Reading the code afterwards showed further wrong results, which 0.1.1 fixes (see the [changelog](https://github.com/hyeonjoong/galgori/blob/main/CHANGELOG.md)).
- The rules against the real program: Claude Code with Claude Haiku was asked to run one command, with one of four hooks that all meant to block it. The three that galgori calls `fail` (exit code 1, text before the JSON, a wrong decision word) let the command run. The correct one stopped it. One run each, repeated once by the reviewer with the same result.
- The recorder saved eight events of six kinds in a real session, with a token in a command masked, and `replay` ran the PreToolUse examples with the one event that fits them.
- The table of 35 events was compared by program with the one in the reference, including which events can block. The reviewer then read the section of each event and corrected rules that were wrong for more than ten of them, such as exit code 2 on PostToolUse, which is a proper way to tell Claude something.

## Related tools

- [hook-gym](https://pypi.org/project/hook-gym/) sends 64 dangerous commands to your hooks and compares the answer with the expected one. It measures what a guard covers. galgori measures whether the hook works at all, so the two fit together.
- [cc-safe-setup](https://github.com/yurukusa/cc-safe-setup) installs ready-made safety hooks. Its `--doctor` and `--lint` check settings and scripts on disk, which overlaps with `look`, and `--blindspots` compares your guards with your past commands.

A short search on 2026-12-30 found no tool that runs any hook with bent input, checks the output fields per event, or plants files. That is no proof that none exists.

## Limits

- It does not judge whether a guard blocks the right things.
- Only command hooks are run. HTTP, MCP, prompt and agent hooks, and hooks with plugin variables, are listed as not run.
- Only `.claude/hooks` and files named in the command are copied. A hook that needs other project files is reported as `cannot tell` when its error message or script names them. If it hides the reason, it can still be called broken here and work at home.
- The `if` condition is not evaluated, so a hook may be tried with a command it would not normally see.
- `look` does not check the text of PowerShell commands, and skips a shell line whose first program it cannot make out.
- Planted files cover common names. A clean result is no proof that a hook runs nothing from the project.
- The rules follow the documentation of 2026-12-30. Later versions of Claude Code may differ.
- What a hook leaves running is ended by its process group. A program that starts a session of its own is not ended, and on Windows a program left by a hook that has finished is neither detected nor ended.

## Development

```bash
pip install -e ".[test]"
pytest -n 2
```

No dependencies. MIT license.
