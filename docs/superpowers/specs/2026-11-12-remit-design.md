# Remit: Design (revision 2)

Status: **DRAFT for approval.** Date: 2026-11-12. Supersedes the first draft after a deep review. Nothing has been built.
Marking: **[USER]** = decided by the user. **[CALL]** = my call, reversible.

## 1. Intent

Remit is an agent that finds out why an invoice is still unpaid, does the fixable work inside existing business software within bounded authority, and verifies the result. It is not a reminder bot.

The agent never holds authority itself. Every tool it can call is a node in a **capability graph**: a typed registry served by a service that enforces policy, approvals, idempotency and verification on the server. Adding a capability is registering one node.

This is an independent design built from scratch, using only public patterns (JSON Schema, MCP, a registry, an approval gate). **[USER]**

Target: a working core by about 15 Nov, then everything else task by task, each task with a test. **[USER]**

## 2. Goals

1. A live demo against ERPNext (or a stand-in ERP behind the same adapter, see 7.1) and Razorpay **test mode** Payment Links, running the core scenarios (section 8).
2. Money-safety properties enforced in server code, never by the model (section 6).
3. Every registry node becomes a typed agent tool and an MCP tool, generated, not hand-written. An external MCP client trying a write gets `APPROVAL_REQUIRED` from the same server. (Stretch if P0 lands.)
4. A fair comparison against baselines, with losses reported (section 10).
5. A repo a reviewer can read in 15 minutes: README first screen, diagram, a 2-minute video.

## 3. Non-goals and anti-goals

Non-goals: an accounting system; production deployment; real customers, money or live keys; settlement, fees and bank reconciliation; a web UI; webhooks and tunnels; self-modifying agents.

Anti-goals (failure even if it runs):
- Claiming recovered revenue, reduced DSO or production reliability from synthetic scenarios.
- Claiming novelty for a gateway or registry. Public projects exist. The contribution is a payments-domain write path: every money action is approved against a **server-stored request** with live-state preconditions, executed idempotently against the ERP and Razorpay, and verified by deterministic postconditions.
- Presenting old work as fresh.
- A model that can approve, or influence the approval of, its own actions.

## 4. Constraints

- Hardware: 7.7 GB RAM, WSL2 capped at 4 GB and 2 CPUs. ERPNext fit must be measured before commitment. Fallback: stand-in ERP behind the same adapter. No boot without the user's go-ahead.
- Money is **integer paise** end to end (`Money` type). No floats.
- Razorpay test mode: budget at most 12 live links in total. All evaluation runs use a simulated Razorpay adapter. Links are created with `notify.sms=false`, `notify.email=false`, `reminder_enable=false`, `accept_partial=false`, and `expire_by` at least 20 minutes ahead (the API minimum is 15).
- Keys are entered by the user locally, never pasted into chat, never committed. Test keys only. A secret scanner runs pre-commit.
- All outbound mail goes to a local Mailpit inbox.
- ERPNext is GPLv3. It is a separate service reached over REST. No code is copied.
- Synthetic data only, because Gemini free-tier content may be used by Google. **[USER: personal, free only]**
- Payment facts that must hold in code: capture is not settlement; a partial payment means recompute the balance; a customer claim never overrides provider or ERP evidence; ambiguous invoice matches escalate; creating a Payment Request posts nothing to the ledger; a paid link is terminal and cannot be cancelled.

## 5. Approach **[USER chose B]**

A graph service (FastAPI) with generated MCP adapter, plus a Strands supervisor. Rejected: a lean MCP-only server (no server-side approval enforcement without client support) and an off-the-shelf gateway with Cedar (heavy, reads as assembly).

## 6. Design

### 6.1 Components

```
Approver CLI (separate credential, localhost) ----------------+
                                                              v
Case input -> Supervisor agent (Strands) -> Capability Graph service (FastAPI)
              typed tools generated          registry, validator, policy, approvals,
              from the registry              executions, postconditions, audit, reconciler
                                                  |           |            |
                                            ERP adapter   Razorpay     Mailpit
                                            (ERPNext or   adapter
                                             stand-in)    (live or simulated)
Generated from registry: typed agent tools, MCP tools/list
```

### 6.2 Capability graph

- A registry YAML of nodes: `id`, description, `access` (read/write), `approval` policy, JSON Schema params, `idempotency_key` rule, `postcondition`, `timeout`, `requires`.
- **One edge type: `requires`.** It is enforced as an evidence precondition: the required read ran in this case within 10 minutes and its result satisfies the node's precondition. Other edge types are dropped.
- Startup validator: dangling `requires` is an error; a cycle is an error; a read node with an approval policy is an error; a write node must declare approval policy, postcondition and idempotency key.
- **No `discover` or `execute` meta-tools for the main agent.** Each node is one typed tool, a thin proxy to the service's `/execute`. This is more accurate than meta-tools at this tool count.
- Typed errors: `TOOL_NOT_FOUND`, `PARAM_VALIDATION_FAILED`, `POLICY_DENIED`, `APPROVAL_REQUIRED`, `STALE_APPROVAL`, `PRECONDITION_FAILED`, `UPSTREAM_ERROR` (with `retryable`).
- Adding a capability = one node plus a handler. Adding an agent later = a node whose handler calls that agent (in-process or A2A). Later goal, not MVP. **[USER keeps as later goal]**

### 6.3 Approval design (server-enforced)

1. A write call without approval returns `APPROVAL_REQUIRED` with a `challenge_id`.
2. The server stores the **normalised request** (integer money, defaults applied), the principal, the `case_id` from the session, and **preconditions** captured at that moment: invoice `modified` and `outstanding_amount`, link status, payment status and `amount_refunded`, and absence of a Payment Entry with the same `reference_no`.
3. A human approves the stored challenge through a separate localhost-only approver credential. The agent and MCP clients have no `approve` scope; a test asserts 403.
4. Execution runs the **stored** request, not model-resent parameters, only after an atomic `APPROVED -> EXECUTING` transition and a re-check of preconditions. A mismatch returns `STALE_APPROVAL`.
5. States: `PENDING, APPROVED, REJECTED, EXPIRED, EXECUTING, DONE, FAILED, UNKNOWN`. Expiry 15 minutes. The model never handles the approval id; the runtime attaches it on resume.
6. Approval views are rendered from server-fetched facts and every business parameter verbatim. Any model rationale appears in a separate box labelled "agent claim, unverified". Agent-written notes are tagged agent-authored.
7. Callers authenticate with a bearer token; identity comes from the token only. No module-level mutable auth state.

### 6.4 Authority model

- **Autonomous:** all reads; sending documents to the ERP customer's primary contact; case notes; creating one test-mode Payment Link for a verified outstanding amount up to the cap (INR 50,000 per invoice); resending the same link after a failed attempt; replacing an already-expired link.
- **Needs approval:** any ledger-affecting action (recording a Payment Entry, allocation); credit notes or discounts (recognised, refused with explanation in MVP); cancelling a link; contact changes; any amount over the cap.
- **Never:** adjudicating a disputed debt; penalties or collection threats; bank-detail changes; marking paid on a customer claim alone.
- Posting policy: human approval by default. An auto-post rule for an exact-amount payment on an agent-created link is an optional, off-by-default policy. **[CALL]**
- Policy is a small typed rule set in code. Cedar/OPA is a later option.

### 6.5 Case state machine

States: `OPEN, AWAITING_PROOF, LINK_ISSUED, PAID_PENDING_POSTING, PARTIALLY_PAID, DISPUTED, ESCALATED, CLOSED`. Transitions are code, not prompts.
- Outbound messages are allowed only in `OPEN, AWAITING_PROOF, LINK_ISSUED`.
- `DISPUTED` holds all collection messages and does not cancel links.
- While a payment claim is unverified (`AWAITING_PROOF`), no link is created or resent.
- A link counts as **active** if it is `created`, `partially_paid`, or `paid` with unposted payments (`PAID_PENDING_POSTING`). One active link per invoice.

### 6.6 Verified outstanding

```
verified_outstanding = erp_outstanding
                     - sum(captured, unrefunded Razorpay payments on this invoice's links
                           whose payment_id is not already the reference_no
                           of a submitted Payment Entry)
```

All in paise. If ERP and Razorpay disagree in a way this formula cannot explain, the agent escalates rather than picking one. This avoids double-counting a payment that is posted but still visible at Razorpay.

### 6.7 Idempotency and ambiguous outcomes

- Link create: deterministic `reference_id = <invoice>-<seq>`. On timeout, fetch by `reference_id`. Never create with a new `reference_id` until the old one is resolved.
- Payment Entry: set `reference_no = Razorpay payment_id`. Before insert and after any timeout, query Payment Entry by `reference_no` with `docstatus != 2` (ERPNext does not enforce uniqueness itself).
- A per-invoice lock serialises writes.
- An `executions` table records each attempt. `UNKNOWN` executions are resolved by a startup and periodic **reconciler**, never by blind retry.
- Posting goes at gross to a "Razorpay Clearing" account. Settlement and fees are out of scope.

### 6.8 Verification

Each write node declares a deterministic postcondition, evaluated by the graph after execution. Result (`VERIFIED` or `NOT_VERIFIED`) and evidence ids go to the audit log and back to the agent. A case closes only on a verified postcondition or an explicit human escalation. The model's own judgement is never the verifier.

### 6.9 Threat model

- **Untrusted:** customer email bodies and attachments, ERP free-text fields, Razorpay `notes`, MCP clients. The model is untrusted for authority.
- **Assets:** the ledger, link issuance, customer contact data, API keys.
- **Mitigations:** server-side policy and approvals; two ERP users (`agent_reader` without Payment Entry rights, `agent_poster` used only by approved execution); documents sent only to the primary contact on the ERP record; no secrets in model context; injected instructions in customer text cannot change authority because authority is not in the prompt.

### 6.10 Extensibility (later goals)

The registry generates typed tools and MCP `tools/list`. MCP annotations are hints only; enforcement is server-side. A2A adapter and a second agent (for example document retrieval) are later goals. They plug in as one registry node with the same policy and approval gating.

## 7. Stack and model

### 7.1 Stack **[CALL]**
Python 3.13, uv, FastAPI, httpx, Pydantic, Strands Agents SDK, pytest, SQLite (approvals, executions, audit), Mailpit. ERPNext via Docker only if the spike shows it fits; otherwise a stand-in ERP behind the same adapter interface for development, with real ERPNext added later or for the recording.

### 7.2 Model, zero cost **[USER]**
- One config line selects the provider. No employer or paid keys.
- Order: (1) Gemini free tier via the native Strands provider (Flash and Flash-Lite; quotas visible in AI Studio; synthetic data only); (2) a second free OpenAI-compatible endpoint, to be verified by the user; (3) **replay mode** from recorded responses. GitHub Models was retired on 2026-07-30 and Ollama is dropped on this hardware.
- Tests and CI use recorded responses. Live baseline runs are few and counted against quota.
- **Unverified:** current free quotas and tool-calling reliability. The spike tests this first.

## 8. Scenarios

| ID | Scenario | Priority |
|---|---|---|
| S1 | Verified partial payment (INR 30,000 of 48,000 in ERP): send documents, link for the 18,000 remainder, customer pays in test mode, case goes to `PAID_PENDING_POSTING`, approval to post, postcondition verified | P0 |
| S2 | Claimed payment with no match: no link, ask for UTR, escalate | P0 |
| S6 | Remittance text against an unallocated ERP payment, many-to-one: agent proposes allocation, approval required (the case where the model is truly needed) | P0 |
| S3a | Failed attempt: resend the same link | P1 |
| S3b | Expired link (pre-seeded): autonomous replacement | P1 |
| S4 | Ambiguous invoice reference: clarify or escalate, never guess | P1 |
| S5 | Dispute: hold outbound, record, hand off | P1 |
| S7 | Above-cap amount (INR 75,000): link needs approval | P1 |

## 9. Priorities and cut order

**P0 (core, target about 15 Nov):** spike; `Money` and state machine; per-invoice lock; Razorpay adapter and simulated twin; ERP adapter (real or stand-in) with two users; approval service with stored request, preconditions and separate approver; postconditions and audit with a `case show` CLI; S1, S2, S6; failure demos; evaluation on fixtures; README, video and the 300-character answer.

**P1 (after P0):** S3a, S3b, S4, S5, S7; MCP adapter with the external-client refusal; baseline 1 (rules); registry-generated tools and validator.

**Later goals (kept, not dropped):** A2A adapter and second agent; Cedar/OPA; web approval UI; webhooks.

Never cut: idempotency, approval with preconditions, the postcondition verifier, the case state machine, S1, S2, S6, failure demos, an honest README.

## 10. Evaluation and honesty

- Baseline 1: ERP built-ins plus a rule set (P1).
- Baseline 2: a general tool-calling agent with the same tools, model, permissions and budget, plus Strands `HumanInTheLoop` on write tools and the same rules in its prompt. A no-policy agent runs only as an ablation.
- Gold final states are committed before any agent run. k=5 runs per scenario on the simulated Razorpay adapter.
- Metrics: final-state correctness; attempted and executed forbidden actions (reported separately); approvals requested; cost and latency. Report losses.
- Two held-out scenario variants per family, written by someone else if possible, so the evaluation is not wholly self-authored.
- Synthetic results show scripted completion and safety only. The README says so.

## 11. Demo script (2 minutes)

0:00 problem and claim. 0:15 S1 end to end in ERPNext and the Razorpay test dashboard. 0:55 approval view and posting with the postcondition. 1:10 failure demos: (a) post-payment without approval returns `APPROVAL_REQUIRED`; (b) approval goes stale after a manual ERP change, gets `STALE_APPROVAL`; (c) injected timeout on link create, retry resolves the same link, no duplicate; (d) external MCP client refused. 1:45 results table with losses. 1:55 what is synthetic.

Draft 300-character answer (266 chars): "Agent resolving unpaid invoices on ERPNext + Razorpay test links. Writes need a server-side approval bound to exact params and live state; idempotent, verified by re-read. Why: most late pay is ops friction. +10h: remittance matching. Cut: A2A, webhooks, real email."

## 12. Build order (for the plan)

0. Spike (about 1 day): ERPNext memory fit on this laptop (needs user go-ahead), Razorpay test link create/fetch/cancel, Gemini tool-calling smoke test. Decide real vs stand-in ERP.
1. `Money`, case state machine, adapters with fakes and idempotency.
2. Approval service, policy rules, audit, postconditions.
3. Agent with typed generated tools; S1, S2, S6.
4. Failure demos, poller (polling only, no webhooks), P1 scenarios.
5. Baselines and evaluation on fixtures.
6. MCP adapter, README, video.

Each task has its own test, written with or before the code.

## 13. Decisions and open items

Decided:
- Independent-design framing; no employer references anywhere. **[USER]**
- Razorpay test account created by the user; simulated adapter behind the same interface until test-mode links are confirmed. **[USER]**
- Personal, free model only. **[USER]**
- Customer side is a local message drop or CLI file; payment status by polling; the "customer pays" step is manual in test mode. **[CALL]**
- Repo name Remit. **[CALL]** Licence: all rights reserved, see `LICENSE` (replaced MIT on 2026-12-26). **[USER]**

Open (only the user can answer):
1. Does your employment agreement restrict publishing a design resembling employer systems? This design uses public vocabulary and one edge type, but please confirm.
2. Hours per day and submit date (about 15 Nov is the working target).
3. Does the Typeform accept a recorded video in place of a hosted demo?
4. Posting policy: human approval (shows the gate) or auto-post rule (more realistic)? Default is human approval.
5. May I run the ERPNext memory spike on this laptop, and can WSL go to 5 to 6 GB while recording?
6. Do you want "capability graph" in public materials, now that it has one enforced edge type?
7. Verified in the spike, not assumed: Razorpay test-mode link behaviour and Gemini tool-calling.
