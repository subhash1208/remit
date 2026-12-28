# Code summary: piece 3

## Files

- New: `src/remit/settlement.py`, `settlement_steps.py`, `records.py`, `agents.py`, `views.py`, `demo.py`, `__main__.py`, `src/remit/web/` (page, script, styles, words in three languages, icon, manifest, fonts with licences)
- Changed: `src/remit/erp.py`, `case.py`, `razorpay.py`, `agreement.py`, `people.py`, `rooms.py`, `api.py`, `README.md`
- Development only: `playwright` in `pyproject.toml` and `uv.lock`, asked for by Boss on 2026-12-25

## Key decisions

- Settlement saves the agreed amounts with its first step and works from those (FR1.6).
- Both companies' books are checked before any link is made or shown (FR1.8).
- One lock per bill around advancing and closing; one lock per bill around an agent's step.
- The JSON shaping moved out of `api.py` into `views.py`.
- The page clears itself when it is left, so Back after sign-out shows nothing private.

## Tests

1297 pass, 84 of them in real Chromium through Playwright. The new Python files had 100% line coverage when measured on 2026-12-25, before the review fixes. Mutation testing ran on settlement, settlement steps and agents; only equivalent mutants are left.

Tests written but not run: none.

## Deviations from the plan

- Extra modules: `settlement_steps.py`, `views.py`, `web/lib.js`, `web/pay.js`.
- The script plays on bill 101 only (FR4.3).
- The buyer confirms the code before seeing the amounts (FR3.5).
- The default origin follows `REMIT_HOST` and `PORT`.
- The bar shows no payment date, because no response carries one.
