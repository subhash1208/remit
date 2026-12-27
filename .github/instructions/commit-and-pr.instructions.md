---
applyTo: "**"
---

# Commits and Pull Requests

## Commit Messages

Use Conventional Commits: `type(scope): description`.

- **type**: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `ci`, `build`, `perf`
- **scope**: the area touched, such as `registry`, `approvals`, `erp`, `razorpay`, `mcp`, `supervisor`, `money`, `docs`, `ci`
- **description**: imperative, lowercase, no trailing period, under 72 characters

Examples:
- `feat(approvals): require server-stored request for payment link creation`
- `fix(money): reject float input at the parser boundary`
- `docs(spec): record idempotency key derivation`

Add a body only when the why is not obvious from the diff. Reference the spec section when a change implements one (for example, `Spec: 6.3`).

Include this trailer at the end of every commit message, unless the user says not to:

```
Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>
```

## One Commit per Review Round

- Each review round gets one focused commit. Do not mix a fix for round 2 into round 1's commit.
- Each commit leaves the project in a state a reviewer can read. Do not commit half a feature.
- Do not squash a reviewer's history without permission.

## Permission

- **Never commit, push, or create a branch without explicit permission from the user** (see `git-safety.instructions.md`).
- Propose the message and the staged file list first. Wait for a yes.
- Stage files by name. Never `git add .` or `git add -A`.
- `git push --force-with-lease` only with explicit permission. Never `--force` on a shared branch.

## Pull Requests

- Title follows the same `type(scope): description` form.
- Body states what changed, why, and which spec sections it implements.
- List the gates that were run, or write "no gates defined yet: design stage". Do not claim a pass that did not happen.
- No unverified metrics, revenue figures, or production claims (see `remit-domain.instructions.md`).
- Keep a PR focused on one spec section or one plan phase. Split unrelated changes.
- Confirm no secrets, real customer data, or live provider keys are in the diff before requesting review.
