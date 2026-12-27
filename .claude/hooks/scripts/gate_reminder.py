#!/usr/bin/env python3
"""PostToolUse hook: after a source file is edited, remind the agent which
quality gate applies. Deterministic nudge — fires every time.

Reads the hook event JSON from stdin, checks the edited file path, and
prints the relevant gate reminder to stdout (which Kiro injects into context).
"""

import json
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw or "{}")
    except (json.JSONDecodeError, ValueError):
        return 0

    tool_input = (
        payload.get("tool_input")
        or payload.get("toolInput")
        or payload.get("input")
        or {}
    )
    path = str(
        tool_input.get("file_path")
        or tool_input.get("filePath")
        or tool_input.get("path")
        or tool_input.get("file")
        or ""
    ).replace("\\", "/")

    if not path:
        return 0

    messages: list[str] = []

    # Python files → ruff + mypy + pytest
    if re.search(r"\.py$", path):
        messages.append(
            "`ruff check` and `mypy` must pass before handoff; `python -m pytest` must pass."
        )

    # Test files
    if re.search(r"(test_|_test\.|\.test\.)", path):
        messages.append("Test file changed — run it now; never hand off an unrun test.")

    # Config files
    if re.search(r"(pyproject\.toml|ruff\.toml|mypy\.ini|justfile)", path):
        messages.append("Build config changed — verify the build still works.")

    if not messages:
        return 0

    sys.stdout.write(f"[quality-gates] {' '.join(messages)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
