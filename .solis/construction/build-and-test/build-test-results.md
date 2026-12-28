# Results, commit b1764e6, 2026-12-26

- `uv lock --check`: Resolved 67 packages in 7ms
- `uv run ruff check .`: All checks passed!
- `uv run ruff format --check .`: 111 files already formatted
- `uv run mypy src`: Success: no issues found in 18 source files
- `uv run pytest -q --color=no`: 1297 passed, 1 warning in 139.27s
- Browser tests alone, real Chromium through Playwright: 84 passed, 1 warning in 80.86s
- `uv build --wheel --offline`: Successfully built remit-0.1.0-py3-none-any.whl

Line coverage, without the browser tests: 98%. `__main__.py` shows 0% because its tests run it as a separate process; the 2026-12-25 run, which followed that process, showed 100%.

| Target | Expected | Actual | Evidence | Verdict |
|---|---|---|---|---|
| NFR1 security | Headers, no inline code, nothing private shown | Holds | `tests/test_web.py`, `tests/browser/test_sign_out.py` | Met |
| NFR2 accessibility | 44 px, keyboard, announcements, language | Holds in Chromium; no screen reader was used | `tests/browser/test_keyboard.py` | Met |
| NFR3 layout | Nothing cut off at 360 px | Holds at four widths, three languages | `tests/browser/test_journey.py` | Met |
| NFR4 reliability | Restart and repeat safe | Holds | `tests/test_settlement.py` | Met |
| NFR5 coverage | At least 80% per new Python file | 99% to 100%, see the note on `__main__.py` | coverage report | Met |
| CI before merge | | | The plan runs no CI Pipeline | N/A |

## Loop-Back Log

None. Faults found by the browser tests and the reviewer were fixed inside code generation, before this stage.
