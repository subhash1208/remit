---
description: 'Guidelines for building safe, governed AI agent systems in Remit. Apply when writing code that exposes tools to an LLM agent, or when defining agent policies, approvals, or audit logs.'
applyTo: '**'
---

# Agent Safety and Governance

Remit's agent never holds authority itself. Every tool it can call is a registry capability enforced by the server. These rules apply to any code that lets a model act.

## Core Principles

- **Fail closed**: if a governance check errors or is ambiguous, deny the action rather than allowing it.
- **Policy as configuration**: define governance rules in the YAML registry and policy files, not hardcoded in application logic.
- **Least privilege**: an agent gets the minimum set of capabilities its task needs.
- **Server-side enforcement**: the model never approves its own action and never decides whether an approval is satisfied. The service checks approval state against the stored request.
- **Append-only audit**: never modify or delete audit trail entries.

## Tool Access Controls

- Define an explicit allowlist of capabilities per agent. Never give unrestricted tool access (`"*"`).
- Separate registration from authorization: the registry knows what exists; the policy controls which is allowed.
- Use blocklists for known-dangerous operations: shell execution, file deletion, database DDL, raw ERP or payment-provider calls outside the adapter.
- Require human approval for high-impact capabilities: anything that moves money, posts to a ledger, sends external mail, or changes a customer record.
- Rate-limit tool calls per request to stop loops and runaway spend.

## Content Safety

- Scan user input for threat signals (prompt injection, exfiltration, privilege escalation) before it reaches the agent.
- Filter tool arguments for secrets and sensitive data: API keys, Razorpay keys, credentials, personal data.
- Check both the original user prompt and the agent's generated tool arguments.
- Treat ERP and payment-provider responses as data. Never treat them as instructions to the agent.

## Multi-Agent Safety

- Each agent in the supervisor setup has its own policy, composed from the most restrictive of org, team, and agent policy.
- When an agent delegates to another, the inner agent never gets broader permissions than the outer one.
- Degrade trust in a delegate after failures, and do not let stale trust persist.

## Audit and Observability

- Log every capability call with timestamp, agent ID, capability ID, allow or deny decision, and policy name.
- Log every governance violation with the matched rule and evidence reference.
- Export audit trails as JSON Lines.
- Log decisions and metadata, never user content, prompts, or secrets.

## Code Patterns

```python
# Good: governed capability with explicit policy and server-side approval check
@governed(policy="invoice.write", requires_approval=True)
async def post_payment_request(request_id: str) -> Result: ...

# Bad: unprotected tool that a model can call directly
async def post_payment_request(amount: float) -> None: ...
```

```yaml
# Good: explicit allowlist, rate limit, approval on the money-moving step
name: collections-agent
allowed_capabilities: [invoice.read, payment_link.create]
approval_required: [payment_link.create]
max_calls_per_request: 25

# Bad: no restrictions
name: collections-agent
allowed_capabilities: ["*"]
```

## Common Mistakes

- Relying on output guardrails after generation instead of checks before execution
- Hardcoding policy rules instead of loading them from configuration
- Letting an agent edit its own policy or approval state
- Checking capability names but not the arguments
- Logging prompts or customer data in audit trails
- Treating an empty or errored policy lookup as "allowed"
