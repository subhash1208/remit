kind: brownfield

## Classification

Existing code, decided by the workspace scan. Pieces 1 and 2 of the bill rooms roadmap are built, reviewed and pushed on `feat/bill-rooms`.

- Language: Python 3.13, typed, checked with strict mypy
- Service: FastAPI 0.168.4, uvicorn 0.58.0, SQLite from the standard library
- Tools: uv (lock file), ruff, pre-commit, GitHub Actions CI on pull requests
- Tests: pytest and hypothesis in `tests/`, cosmic-ray for mutation testing
- Code: `src/remit/`. Example: `examples/settle_bill.py`
- Approved design: `docs/superpowers/specs/2026-12-22-bill-rooms-design.md`
- Approved plan for this run: `docs/superpowers/plans/2026-12-22-03-web-app.md`
- Screens: `docs/design/Main.dc.html`, `docs/design/Phone.dc.html`
