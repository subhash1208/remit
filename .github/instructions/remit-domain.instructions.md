---
applyTo: "**"
---

# Remit Domain Rules

Remit finds why an invoice is unpaid, does the fixable work in existing business software within bounded authority, and verifies the result. The source of truth is `docs\superpowers\specs\2026-11-12-remit-design.md`. Cite its section numbers when a rule comes from it.

## Money

- **Integer paise everywhere.** Use the `Money` type (spec section 4). Never use floats, `Decimal` with implicit rounding, or rupee strings for arithmetic or storage.
- Convert only at the edges: parsing input and rendering output for a human.
- A partial payment means recompute the balance. Never assume the invoice is settled because a payment exists.

## Approval and Authority

- **Money-moving actions are approved and enforced server-side.** The model never approves its own action, and never decides that an approval is satisfied (spec 6.3).
- Approval binds to a **server-stored request** with live-state preconditions. Check them again at execution time.
- The agent holds no authority of its own. Each capability is a registry node with explicit authority bounds (spec 6.4).
- An approver credential is separate from the agent's credential.

## Idempotency

- Every money-moving or ledger-posting call carries an idempotency key derived from the request, and the key is stored before the call.
- A retry with the same key returns the stored result. It never repeats the side effect (spec 6.7).
- Unknown outcomes (timeouts, lost responses) are reconciled against the provider or ERP. They are not blindly retried.

## Evidence Over Claims

- Capture is not settlement. Creating a Payment Request posts nothing to the ledger. A paid link is terminal and cannot be cancelled.
- A customer's claim never overrides provider or ERP evidence.
- An ambiguous invoice match escalates to a human. It is not guessed.
- Outstanding amounts are verified against ERP and provider data (spec 6.6).

## Architecture

- Capabilities are defined once in the YAML registry. The typed agent tools and the MCP adapter are generated from it, never hand-written in parallel.
- The MCP surface enforces the same approval rules. An external client attempting a write gets `APPROVAL_REQUIRED` from the same server.
- ERPNext (or the stand-in ERP) and Razorpay are reached through adapters. Business logic does not call provider SDKs directly.

## Data and Secrets

- **Synthetic data only.** No real customers, invoices, or money.
- **Test mode only.** Razorpay test keys, test Payment Links, and a local Mailpit inbox for all mail. Never send mail outside Mailpit.
- Keys are entered locally by the user. They are never pasted into chat, committed, logged, or written to fixtures.
- Razorpay live-link budget: at most 12 links in total. Evaluation runs use the simulated Razorpay adapter.
- Link creation uses `notify.sms=false`, `notify.email=false`, `reminder_enable=false`, `accept_partial=false`, and `expire_by` at least 20 minutes ahead (spec 4).

## Anti-Claims

- Do not claim recovered revenue, reduced DSO, production reliability, or production readiness from synthetic scenarios.
- Do not claim novelty for a gateway or registry pattern. Public projects exist. The contribution is the payments-domain write path.
- Do not present older work as new.
- Every metric in docs or the README needs a reproducible source, or it does not get published.
