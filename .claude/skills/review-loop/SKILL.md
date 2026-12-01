---
name: review-loop
description: 'This skill should be used when the user asks to "review this", "verify my changes", "quality-check", or "check before merge" on uncommitted work, or types /review-loop. Covers running the bounded review-and-fix loop until GREEN, or escalating after 5 rounds, and on GREEN proposing the commit for the reviewed paths without making it. Do NOT use it when the user wants an opinion rather than a verdict: "what do you think of this function", "is this approach right", "spot anything wrong here" are reads, and this skill would answer them by running the gates and drafting a commit. When the code does not exist yet, that is /ship-feature; when a gate is already failing and the cause is not yet understood, that is /fix-failure.'
argument-hint: 'Optional: what changed'
---

# Review loop

Run the bounded review loop on the current changes. Execute the procedure below yourself, following `.github/instructions/orchestration.instructions.md`, and delegate review to `reviewer` and fixes to `implementer`.

0. **Establish the review scope before anything else, and carry it through every round.** "The current changes" is not a scope — it is whatever happens to be dirty. Run `git status --short` and `git diff --stat`, then decide, against the user's actual request, which of those paths this review covers.

   Nothing downstream can do this for you. The `reviewer` is a cold start that reads `git diff` against the working tree, so an unscoped delegation has it review **every** dirty file, including anything a human left mid-flight. A RED raised on one of those flows verbatim into step 3, and the `implementer` then "fixes" work that was deliberately unfinished — correctly, per its instructions, and entirely wrongly. The same list is what the commit proposal in step 2 names, so `never git add -A` is unenforceable without it.

   If the dirty set is wider than the request and you cannot tell which files belong to it, **ask**. That is the ambiguous-requirements exception to the no-pause rule, and it is far cheaper than the alternative: another author's work silently rewritten and then committed under your message.

1. Delegate to the `reviewer` subagent, **naming the step-0 paths as the scope**. It runs the gates defined in the Gates section of `.github\copilot-instructions.md` in order: `just check` (ruff lint and format check), `just typecheck`, `just test` (pytest). Then it inspects the diff for correctness, test depth, money safety (amounts as integer paise, never floats), server-side approval enforcement, idempotency, spec traceability and scope creep.

   The repo has no Python code yet, so these recipes do not run today and the justfile does not exist. Until it does, the gate line is `no gates defined yet: design stage`, quoted verbatim. Do not report a pass for a gate that did not run.

   **Do not hand it a list of which gates are "unconditional".** Applicability is decided by the diff, not fixed by this file. A diff touching only `.md` or `.github\` has no code for `just test` to exercise, and the reviewer can rule that gate out. Restating a gate list here only gives it somewhere to drift out of sync. Every gate ruled out must be named with its reason: "not applicable" is a verdict, "skipped" is not.

2. On `VERDICT: GREEN` — delegate to `memory-updater` with a summary of what changed and what was learned, if the work produced a durable fact. Then **propose the commit and stop**. Do not commit and do not create a branch. Both need the user's explicit request in the current message (`git-safety.instructions.md`).

   Report the proposal:
   - the current branch, from `git rev-parse --abbrev-ref HEAD`. If it is `main`, say so: the user picks a feature branch, and nothing is committed to `main` directly;
   - the exact file list, the step-0 paths and nothing else. Name each file; never `git add -A`;
   - a Conventional Commits message in the form `type(scope): description`, with the trailer from `commit-and-pr.instructions.md`;
   - the gate results, verbatim, and that secret scanning is not configured yet, so the reviewer checked the diff for secrets by reading it.

   Then end with the decision you need: approve this message and file list, or ask for the commit. Done.

3. On `VERDICT: RED` — pass the `## Required Fixes` list **verbatim** to the `implementer` subagent. Do not summarise or reinterpret it. Include the original spec as context. Do not ask the user first.

4. Re-review. Increment the round counter.

**Round 3 is a decision point.** Read the reviewer's `## Why this is not converging` section before re-spawning. If it concludes the spec is wrong or the requirement is ambiguous, escalate immediately rather than continuing.

**Hard cap: 5 rounds.** On round 5, stop and report:

```markdown
## ESCALATE — 5 review rounds exhausted

**Still failing:** <what>
**Tried:** <each approach, one line>
**Root disagreement:** <why reviewer and implementer are not converging>
**Decision needed from you:** <the specific choice>
```

Five failed rounds means the spec is wrong, not the code. Do not attempt a sixth round.
