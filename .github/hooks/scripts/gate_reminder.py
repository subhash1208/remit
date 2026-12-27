#!/usr/bin/env python3
"""PostToolUse hook: after a source file is edited, remind the agent which
quality gate applies. Deterministic nudge — fires every time.

Reads the postToolUse event JSON from stdin, checks the edited file path, and
returns the relevant gate reminder as additionalContext for the model.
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

    tool_input = payload.get("tool_input") or payload.get("toolInput") or payload.get("toolArgs") or {}
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except ValueError:
            tool_input = {}
    if not isinstance(tool_input, dict):
        tool_input = {}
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

    # Python source and tests → ruff + mypy + pytest
    if re.search(r"(^|/)(src|remit|tests)/", path) or re.search(r"\.py$", path):
        messages.append(
            "`ruff check .`, `mypy` and `python -m pytest` must pass before handoff."
        )
    if re.search(r"(^|/)(src|remit)/", path) and not re.search(r"test", path):
        messages.append("Changed Remit source — new behavior needs a test.")

    # YAML registry → verify it still loads and validates
    if re.search(r"(^|/)registry/", path) and re.search(r"\.ya?ml$", path):
        messages.append(
            "Registry YAML changed — verify it still parses and validates against the capability schema."
        )

    # Test files
    if re.search(r"(test_|_test\.)", path):
        messages.append("Test file changed — run it now; never hand off an unrun test.")

    # Config files
    if re.search(r"(pyproject\.toml|ruff\.toml|mypy\.ini|setup\.cfg|justfile|Makefile)", path):
        messages.append("Build config changed — verify the build still works.")

    if not messages:
        return 0

    print(json.dumps({"additionalContext": f"[quality-gates] {' '.join(messages)}"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
