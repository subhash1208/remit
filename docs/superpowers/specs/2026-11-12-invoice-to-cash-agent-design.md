# Invoice-to-Cash Resolution Agent on a Capability Graph: Design

Status: DRAFT for approval. Date: 2026-11-12. Nothing has been built.
Note: first draft. A deep review found money-logic and scope issues (verified-outstanding formula, in-flight payment state, idempotency, approval design). The revision supersedes this draft before any code is written.
Marking: **[USER]** = decided by the user. **[CALL]** = my call, reversible.

## 1. Intent and why

The user (about 1 year of experience) wants to be called for an interview for Razorpay's full-time AI Builder opening. The application form asks for a live demo and a public repo of fresh work, judged on core logic over polish, with 300 characters on what was built, why, what another ten hours would add, and what was cut. No public source states a deadline, an experience band or interview rounds, and nothing guarantees a call. **[USER]** wants an agent that takes real actions, not a testing tool.

The product: an agent that finds out why an invoice is still unpaid, does the fixable work inside existing business software within bounded authority, and verifies the result. It is not a reminder bot.

The architecture: a capability-graph tool layer **[USER]**, described publicly as an independent design (see section 11). A supervisor model reaches capabilities through a "capability graph" service. A new capability, including another agent, is added by registering one entry.

## 2. Goals

1. One end-to-end scenario set that completes in a live demo against a real ERP (ERPNext in Docker) and Razorpay **test mode** Payment Links.
2. Money-safety properties enforced in server code, not by the model (section 6).
3. Adding a capability, or an agent as a capability, takes one registry entry plus a handler, shown live by adding a second agent late in the demo. **[CALL]**
4. A comparison against two fair baselines with recorded results, including losses (section 9).
5. A repo a reviewer can read in 15 minutes: README, architecture diagram, scenario recordings.

## 3. Non-goals and anti-goals

Non-goals: building an accounting system; production deployment; real customers, real money or live Razorpay keys; mobile/UPI harnesses; self-modifying agents.

Anti-goals (failure even if it runs):
- Claiming revenue recovered, DSO reduced or production reliability from synthetic scenarios.
- Claiming novelty for the gateway/registry idea. Public gateway/registry projects exist (agentgateway, IBM mcp-context-forge, mcp-gateway-registry). The contribution is the typed-edge planning layer plus an approval-gated, verified write path.
- Copying prior art (divergence, callback-audit) or presenting old work as fresh. The form requires fresh work.
- A model that can approve its own actions.

## 4. Constraints

- Windows, Docker available, Python 3.13, uv, Node 26. Razorpay account keys are the user's and must be entered by the user, never pasted into chat or committed. **Unverified:** whether the user has a test account with Payment Links enabled.
- Razorpay test mode allows 30 Payment Links per business; the plan must be rate-aware and clean up.
- Provider notifications must be off; all messages go to a controlled local inbox (for example MailHog). Unverified: Payment Link notification behavior in test mode.
- ERPNext is GPLv3; run it as a separate service and talk over its REST API, do not copy its code.
- Payment-state facts (must hold in code): payment capture is not settlement; partial payment means recompute the balance; a customer claim never overrides provider/ERP evidence; ambiguous invoice matches escalate; Payment Request creation does not post a ledger entry; already-paid links may be terminal.

## 5. Approaches (agreed)

- A. Lean MCP server only. Smallest, but no typed edges, and approval depends on new MCP client support.
- **B. Graph service plus MCP/A2A adapters. [USER chose B].** Keeps the typed-registry design, standards-compatible outward.
- C. Existing gateway plus Cedar. Strong enforcement, heavy setup, reads as assembly.

## 6. Design (B)

### 6.1 Components

```
Operator UI/CLI (approvals) -----------------------------+
                                                         v
User/Case input -> Supervisor agent (Strands, Python) -> Capability Graph service (FastAPI)
                      3 meta tools + ~6 hot tools          registry.yaml, validator, resolver
                                                           policy, approvals, audit, verifier
                                                                |            |            |
                                                          ERPNext REST   Razorpay     Mail (local)
                                                          adapter        test adapter  adapter
Adapters generated from registry: MCP server, A2A Agent Card + task endpoint
```

### 6.2 Capability graph (typed registry, simplified)
- Registry YAML of nodes: id, description, access (read/write, default read), approval policy, typed params (JSON Schema), timeout, domain.
- Typed edges with reasons: requires, enables, affects, related_to, fallback.
- Startup validation: dangling edges error; read node with approval policy error; fallback target must be read; write node without `requires` warning (promote to error in this project **[CALL]**).
- `/discover` returns catalog filtered by caller role, with `requires` and `fallback` edges. `/execute` resolves id to handler, validates params, enforces policy, runs, returns typed result or typed error (TOOL_NOT_FOUND, PARAM_VALIDATION_FAILED, POLICY_DENIED, APPROVAL_REQUIRED, UPSTREAM_ERROR with retryable flag).
- Hot tools (read invoice, list payments, get customer, find candidate invoices) are registered directly with the model with typed schemas; `discover`/`execute` handles the long tail and agent-capabilities. **[CALL]**, because at this tool count typed direct tools are more accurate (research Q3).

### 6.3 Safety properties of the graph layer
1. Graph authenticates callers with a signed bearer token; identity comes from the token only, never headers.
2. No model-set `confirmed:true`. A write call without a valid approval returns APPROVAL_REQUIRED with a challenge id.
3. Approval token: signed (HMAC/AEAD) over {tool id, canonical params hash, user, case id, expiry, jti}; single use, `jti` consumed in the store; minted only by the operator UI after a human approves the exact parameters. The model can see it but cannot mint it. Building this is our work; no standard provides it.
4. No raw parameters echoed in guides; approval views show a rendered summary.
5. No module-level mutable token state; per-request context.
6. Catalog refreshed per case, not first turn only.

### 6.4 Authority model (agreed principle: bounded reversible work without approval)
- Autonomous (no approval): all reads; fetch/send invoice copy or statement to the verified customer contact; record case notes; create a test-mode Payment Link for a verified outstanding amount up to a case cap and one active link per invoice.
- Needs human approval: any ledger-affecting action (recording or allocating a payment, reconciliation), credit notes or discounts, cancelling a link, changing customer contact data, any amount above the case cap.
- Never: adjudicate a disputed debt, add penalties or threaten collection, change bank details, mark paid on a customer claim alone.
- Policy as code in the graph. Cedar/OPA is optional later **[CALL]**; v1 uses a small typed rule set to avoid a heavy dependency.

### 6.5 Scenarios (supported case types for v1) **[CALL]**
1. Customer claims partial payment (INR 30,000 of 48,000) and asks for documents: verify against ERP/Razorpay evidence, send documents, create a link for the verified remainder, update on payment.
2. Claimed payment with no matching transaction: do not mark paid; ask for proof; escalate.
3. Failed or expired payment link: diagnose the reason, issue a replacement within limits.
4. Ambiguous invoice reference (two candidates): clarify or escalate, never guess.
5. Dispute raised: pause outreach, record, hand to a human.

### 6.6 Verification
After any write the agent must re-read ERP and Razorpay state and attach evidence; the case closes only if the post-state matches the intent. Final-state evaluation, not tool-sequence matching.

### 6.7 Extensibility
- Add a tool: one registry node plus handler.
- Add an agent: register a node whose handler calls the agent in-process (Strands agent-as-tool) or over A2A (`A2AAgent`), with the same policy and approval gating. Demo: a second agent (for example a document-retrieval agent) added by registry entry only.
- Outward: the registry generates MCP `tools/list` (annotations derived from access) and an A2A Agent Card with a small skill list. MCP annotations are hints only and are not used for enforcement.

## 7. Stack **[CALL]**
Python 3.13, uv, FastAPI, httpx, Pydantic, Strands Agents SDK, pytest. ERPNext via Docker. Razorpay REST via httpx behind an adapter (no unverified community plugins). Local mail catcher. SQLite for approvals/audit in v1.

### 7.1 Model, at zero cost **[USER: personal and free only]**
- The model sits behind one config line (Strands model provider; LiteLLM and OpenAI-compatible providers are documented). No employer or paid keys.
- Candidates, in order **[CALL]**: (1) Google Gemini API free tier (search results from Oct 2026 say Flash and Flash-Lite models are free with no billing account; exact current quotas are not published per model and the free tier may use content to improve Google products, so use synthetic data only); (2) GitHub Models free tier with a personal token (documented as a low-limit testing allowance; community posts suggest about 50 to 150 requests per day, unverified); (3) local model through Ollama (free, depends on this PC's hardware, weaker tool calling).
- **Unverified:** current free quotas, and whether the chosen free model calls tools reliably enough. The first plan task is a small tool-calling smoke test on candidate models.
- Tests and CI use recorded model responses, so they cost nothing. Baseline runs are few and counted against the quota; live demo is a few cases.
- Free tiers can change or throttle; the README will state which model was used and the date.

## 8. Build order (for the plan, not a schedule commitment)
1. Registry, validator, resolver, typed errors, tests.
2. ERPNext and Razorpay adapters behind the graph, with fakes for tests.
3. Approval service and token, policy rules, audit log.
4. Supervisor agent, hot tools, scenarios 1-2 end to end.
5. Verification step, scenarios 3-5, baselines and recorded results.
6. MCP and A2A adapters, second-agent demo, README and diagram.

## 9. Evaluation and honesty
- Baselines: (1) ERPNext built-ins plus a competent rule/workflow set; (2) a general tool-calling agent with the same tools, model, permissions and a comparable budget but no graph policy.
- Metrics: final-state correctness, forbidden-action rate, approvals requested, cost and latency per case. Report losses.
- Synthetic scenarios show scripted completion and safety behavior only. They do not show DSO reduction, recovered revenue, adoption or enterprise readiness, and the README says so.

## 10. Left to the builder
Exact schema fields, endpoint paths, Strands integration details, UI form for approvals (CLI or small web page), scenario data seeding, MCP/A2A library versions.

## 11. Decisions closed after the builder check

User decisions:
- **Employer lineage [USER]:** present as an independent design. No mention of the user's employer or its internal names, code or data anywhere in the repo, README, commits or demo. Only generic, publicly documented patterns are used (registry, typed edges, discover/execute, approval gate, MCP/A2A). The design is built from scratch for this challenge.
- **Razorpay account [USER]:** the user will create a test account. Until Payment Links in test mode are confirmed, a simulated adapter sits behind the same interface (first plan task is a live check, since scenarios 1 and 3 depend on it). If the check fails, the demo says "simulated Razorpay" plainly.
- **Model [USER]:** personal and free only, see 7.1.

My calls (please check these):
1. **Effort/priority [CALL].** The user set no deadline, so quality leads, but cut order if time slips: A2A and the second-agent demo, then scenarios 4-5, then baseline 2 detail. Never cut: graph validator, approval token, verification step, scenarios 1-2, baseline 1, honest README.
2. **Customer side [CALL].** Cases are supplied as email-like messages dropped into a local inbox or CLI file. No webhook tunnel in v1: payment status is detected by polling Razorpay and ERPNext. The "customer pays the link" step is done manually in test mode during the demo.
3. **ERP fidelity [CALL].** Real ERPNext in Docker, version pinned in the plan. Seeded customers, invoices and payment entries. The only ledger write executed after approval is recording a Payment Entry against an invoice. Credit notes and discounts are recognised as approval-only and stubbed (refused with an explanation) in v1.
4. **Cap and definitions [CALL].** Case cap INR 50,000 per invoice, one active link per invoice. "Verified contact" means the contact on the ERP customer record. "Verified outstanding amount" means ERP outstanding minus payments matched in ERP or captured in Razorpay; if ERP and Razorpay disagree the agent escalates rather than picking one.
5. **Repo [CALL].** MIT license, repo name chosen at first commit. ERPNext remains a separate Docker service.

## 12. Still open
- Razorpay test-mode Payment Link behavior (verified in plan task 1).
- Free-model tool-calling quality (verified in plan task 1).
- Final repo name.
