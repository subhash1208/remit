# Security Policy

## Supported versions

Remit is pre-release and under early development. Only the `main` branch is supported.

## Reporting a vulnerability

Do not open a public issue for a security problem.

Email the maintainer, **@subhash1208**, with:

- a description of the issue and its impact,
- steps to reproduce, or a proof of concept,
- the commit or branch affected.

You will get an acknowledgement within 5 business days. Please allow reasonable time for a fix before public disclosure.

## Scope and design guardrails

Remit moves money-related instructions, so these are treated as security requirements, not preferences:

- **Test mode only.** Razorpay keys must be `rzp_test_*`. Any `rzp_live_*` key in the repo is a critical finding.
- **Synthetic data only.** No real personal, bank, or tax data in code, fixtures, logs, or docs.
- **Mail goes to Mailpit.** No code path may deliver mail to a real address.
- **Approval and ledger rules are enforced in server code**, not by a language model. Bypasses of those rules are in scope.
- **Integer paise.** Floating-point money math that changes a payable amount is a defect.
- **No secrets in git.** `gitleaks` runs in pre-commit and CI. If a secret is committed, rotate it first, then remove it from history.

## Handling secrets

- Keep credentials in `.env` (git-ignored) or the environment.
- Never paste keys into issues, PRs, logs, or agent prompts.
- If you believe a key leaked, report it through the channel above immediately.
