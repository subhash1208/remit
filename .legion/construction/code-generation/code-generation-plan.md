# Code plan: piece 3

## Summary

- Builds: settlement, scripted agents, the screens in three languages, and the demo runner
- Touches: `src/remit/`, `src/remit/web/`, `tests/`, `README.md`
- Tests: every test named in the approved plan, plus one per settled gap; unit, property, HTTP and page checks
- Adds: 2 data elements (`BillSides.reason`, the settlement steps table); see Assumptions

Rules and interfaces: `docs/superpowers/plans/2026-12-22-03-web-app.md` and `.legion/inception/requirements-analysis/requirements.md`.

## Testing Contract

- Method: TDD, as the approved plan orders it. For each unit the tester writes failing tests, the implementer makes them pass, the tester signs off.
- Command: `uv run pytest <exact test files> -q --color=no`; the full suite is `uv run pytest -q --color=no`.
- Coverage floor: 80% of lines in the new Python files, measured in Build and Test.
- Gates, in order: `uv lock --check`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`, `uv run pytest -q --color=no`.

## Steps

### u1-settlement

- [x] 1. Red: `tests/test_settlement.py`, additions to the ERP, case, Razorpay and agreement tests (FR1.1 to FR1.12, NFR4)
- [x] 2. Green: `erp.py`, `case.py`, `razorpay.py`, `agreement.py` changes; new `settlement.py` with the append-only table `settlement_steps` (seq, bill_id, at, kind, body)

### u2-agents

- [x] 3. Red: `tests/test_agents.py` (FR2.1 to FR2.7)
- [x] 4. Green: `records.py`, `agents.py`, and `bills_of` and `owner_language` in `people.py`

### u3-screens

- [x] 5. Red: `tests/test_web.py`, additions to the API tests (FR3.1 to FR3.9, NFR1 to NFR3)
- [x] 6. Green: API additions and `src/remit/web/`

### u4-demo

- [x] 7. Red: `tests/test_demo.py` (FR4.1 to FR4.6)
- [x] 8. Green: `demo.py`, `__main__.py`, a short README section
- [x] 9. Pictures at four widths in three languages, checked and fixed (FR4.5, NFR2, NFR3)

## Assumptions

- `BillSides.reason` (step 6): the approved design shows a reason per stuck bill (design, section 5, item 1).
- `settlement_steps` (step 2): the approved plan asks for an append-only table without naming it.

## Plan Approval

Not required for this approval setting.
