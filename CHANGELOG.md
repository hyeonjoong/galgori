# Changelog

## 0.1.1 (2026-12-30)

Wrong results that are fixed:

- `try` and `replay` said `cannot tell` instead of naming the fault when a hook wrote its reason to stdout, or text around its JSON, and its script mentioned any file or folder of your project. Such a hook passed with exit code 0 even when its decision was lost.
- `try` counted one wrong output field twice, once as an error and once as a warning.
- `look` reported errors for commands that work: PowerShell commands, an apostrophe in a comment or a here-document, `env` with options, and shell functions. These are now left unchecked where galgori cannot read them.
- `look` crashed when `type` in a settings file was a list or an object.

## 0.1.0 (2026-12-30)

First release: static checks of hooks in settings files (`look`), real runs with made-up events for all 35 documented events (`try`), a recorder that masks secrets (`record`) and runs with recorded events (`replay`). JSON output and exit codes for CI.
