## What and why

<!-- What changes, and why. Link the issue or spec section. -->

Closes #

## Spec sections implemented

<!-- For example: docs/superpowers/specs/2026-11-12-remit-design.md section 4.2. Write "none" for docs-only changes. -->

## Type of change

- [ ] feat: new capability
- [ ] fix: bug fix
- [ ] perf: performance change
- [ ] docs: documentation or spec only
- [ ] refactor / test / chore / ci / build: no behavior change

## Gates

Paste the verbatim output of each gate. A result without output does not count.

```
just check
<output>

just typecheck
<output>

just test
<output>

just audit
<output>

just ci
<output>
```

## Checklist

- [ ] PR title is a Conventional Commit: `type(scope): description`.
- [ ] Money is integer paise end to end. No `float` in money paths, fixtures, or expectations.
- [ ] Fixtures and examples use synthetic data only.
- [ ] Razorpay test mode only. No `rzp_live_*` key and no live endpoint.
- [ ] No secrets, keys, or credentials in code, tests, or logs.
- [ ] Approval is enforced server-side. The model never approves or influences its own approvals.
- [ ] New behavior has tests. Each new branch has a test that takes it.
- [ ] Spec or docs updated if behavior changed.
- [ ] Review findings (if any) are addressed or explained below.

## Notes for reviewers

<!-- Anything risky, anything deliberately left out, and how to verify by hand. -->
