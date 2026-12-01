---
applyTo: "**"
---

# No Heredoc File Operations

This applies to every agent and every file operation in Remit. It takes precedence over any other habit.

## The Problem

Shell heredocs and redirections corrupt files in this environment (Windows PowerShell, VS Code terminal). They cause:

- Mangled content from quote, backtick, and `$` escaping failures
- Truncated files when a command is interrupted
- Encoding and line-ending damage
- Silent overwrites of files the agent did not mean to touch

## The Rule

**Before writing ANY terminal command that creates or modifies a file, STOP.**

Ask: "Am I about to use a heredoc, `Set-Content`, `Add-Content`, `Out-File`, `echo`, `>`, `>>`, or `tee` to write content into a file?"

If YES, **do not execute it.** Use the file editing tools instead.

## Forbidden Patterns (PowerShell and POSIX shells)

```powershell
# ALL OF THESE CORRUPT FILES. NEVER USE THEM.
@'
...
'@ | Set-Content file.md
Set-Content -Path file.py -Value "..."
Add-Content file.md "..."
"..." | Out-File file.md
"..." > file.md
"..." >> file.md
... | tee file.md
python - <<'PY' ... PY
cat > file << EOF ... EOF
```

## Required Approach

- **New files**: use the `create` tool.
- **Modify existing files**: use the `edit` tool, one targeted change per call. For large changes, make several `edit` calls.
- **Delete files**: use `Remove-Item` or `rm`, or the environment's delete tool.

## Terminal Is Allowed For

- `pip install`, `uv` and other package commands after a manifest change
- `ruff check`, `mypy`, `python -m pytest` (once those gates exist)
- `git status`, `git diff`, `git log`, and other read-only git commands
- Running existing code: `python -m ...`, `docker compose ...`
- Filesystem navigation: `Get-ChildItem`, `Set-Location`, `New-Item -ItemType Directory`
- `curl` or `Invoke-WebRequest` for reading responses, but not for writing file content

## Terminal Is Forbidden For

- Any file creation or modification with content
- Any heredoc syntax (`<<`, `@'...'@` piped to a file)
- Any multi-line string redirected into a file

If a command's output is a file the user needs, have the tool that produces it write it, or write it with the `create` tool from the output you received.
