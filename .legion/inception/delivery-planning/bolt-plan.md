# Bolt plan

A Bolt is one build pass over a piece of the work, ending in something that runs.

1. **u1-settlement.** Done when bill 101 closes in tests with matching records, also after timeouts and restarts. Proves that payment and closing never repeat a step.
2. **u2-agents.** Done when scripted agents reach the ₹15,000 offer. Proves that server rules, not the script, decide what goes through.
3. **u3-screens.** Done when the page tests pass. Proves that both sides can act on one clear next step.
4. **u4-demo.** Done when bill 101 is settled over HTTP and the pictures are checked. Demo: `uv run python -m remit`.

Verification command: `uv run pytest -q --color=no`. The check in a real browser is separate, in Build and Test.

## Assumptions & Open Questions

None.
