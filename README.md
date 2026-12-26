# Remit

Invoice-to-cash resolution agent.

An agent that works out why an invoice is still unpaid, does the fixable work inside existing business software within bounded authority, and verifies the result. Money-moving actions are approved and enforced on the server, never by the model.

Status: early build. In place: integer-paise `Money`, the case state machine, simulated Razorpay and ERP adapters, and a bill room where two owners approve one amount, with scripted agents in place of AI and a web demo. No AI model, real payment service or real ERP is connected, and there is no evaluation or MCP adapter. See `docs/superpowers/specs/`.

Planned: AI agents, capability-graph tool layer, ERPNext adapter, Razorpay test-mode Payment Links adapter, evaluation against fair baselines.

Everything here is synthetic test data. Nothing in this repo proves recovered revenue or production readiness.

License: MIT. The bundled fonts are under the SIL Open Font License; the texts are in `src/remit/web/fonts/` (`OFL-*.txt`).

## Run the demo

```
uv run python -m remit
```

It prints one join link for Kiran (the seller) and one for Meera (the buyer). Open each in its own browser, or one in a private window. The one-time codes appear at `/demo/inbox`. Approve the amount on both sides, pay as Meera on the stand-in payment page (no real money), then record and close as Kiran.

`PORT` (default 8000), `REMIT_HOST` (default `127.0.0.1`) and `REMIT_ORIGIN` (default: from the host and port) change the address. Set `REMIT_ORIGIN` to the address browsers really use, or their actions are refused. The demo pages have no sign-in, so do not expose them to a network you do not trust.

Data is kept in a temporary folder and removed when the demo stops. Restart it to settle bill 101 again.
