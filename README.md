# Remit

Invoice-to-cash resolution agent.

An agent that works out why an invoice is still unpaid, does the fixable work inside existing business software within bounded authority, and verifies the result. Money-moving actions are approved and enforced on the server, never by the model.

Status: early build. Step 1 of the build order is in place (integer-paise `Money`, case state machine, simulated Razorpay and ERP adapters). The approval service, agent, demos, evaluation and MCP adapter are not built. See `docs/superpowers/specs/`.

Planned: capability-graph tool layer, ERPNext adapter, Razorpay test-mode Payment Links adapter, approval service, evaluation against fair baselines.

Everything here is synthetic test data. Nothing in this repo proves recovered revenue or production readiness.

License: MIT.
