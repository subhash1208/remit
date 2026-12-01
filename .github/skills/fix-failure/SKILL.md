---
name: fix-failure
description: 'This skill should be used when the user says something is "broken", "failing", or "erroring", asks to "fix the build", "fix this test", "debug this", or "why is CI red", or types /fix-failure. Covers classifying, reproducing, root-causing, and fixing a failing test, type error, runtime exception, or quality gate, when the root cause is not yet understood. Do NOT use it when the cause is already known and the fix is a plain edit: a wrong import path, a typo in an assertion, a missing field the error message names outright. A hypothesis loop buys nothing there. A failing dependency audit reads like a failing gate but is not a debugging problem: that is /dependency-audit.'
argument-hint: 'Paste the error or the failing command'
---

# Fix a failure

Follow the procedure below yourself, per `.github/instructions/orchestration.instructions.md`. You do not write product code, so it runs through three stages: `researcher` finds the root cause, `implementer` makes the fix, and the gates confirm it. Do not change any code until the failure has been reproduced and classified.

The repo has no Python code yet, so `just check`, `just typecheck` and `just test` do not run today. Until the justfile exists, the gate line is `no gates defined yet: design stage`, quoted verbatim. Do not report a gate as passing when it did not run.

0. **Classify** — name the failure before touching it. Which gate or command failed (`just check`, `just typecheck`, `just test`, or another command), and which class it is: test failure, type error, runtime exception, lint or format violation, or dependency resolution failure. A dependency resolution or advisory failure belongs to `/dependency-audit`, not here. A failure whose cause is already named in its own message is a plain edit: hand it straight to `implementer` with the message, and skip to step 4.

1. **Reproduce** — run the exact failing command. Capture real output, not a paraphrase. Strip ANSI escape codes before grepping, and after any pipe read the exit status of the first command, not the last. If the failure depends on a running service (the FastAPI app, Mailpit, Razorpay test mode), confirm that service is running and on the expected port first. A stale process can reproduce the wrong failure. Use Razorpay test keys and synthetic data only.

2. **Localise** — read the stack trace bottom-up to the first frame in the project's own package, not in a library. Search for that symbol.

3. **Root cause** — delegate to the `researcher` subagent with one question: what is the root cause of this failure, with the reproduced output pasted in full and the first project frame named. The researcher is read-only. It returns one specific, falsifiable cause at `path:line`, and the hypotheses it ruled out. Forward its report verbatim to the following stage. Do not add a cause the researcher did not establish.

4. **Fix and verify** — delegate to `implementer` with the root-cause report pasted in full and the failing command. The implementer makes the smallest change that removes the root cause, and writes or updates the regression test in step 6 as part of the same stage. Then it re-runs the original command, followed by `just check`, `just typecheck`, and `just test`, and pastes their output verbatim, for example `42 passed`. Coverage is part of this step because a fix is usually a guard, a null check, an early return or an `except` clause, which adds a new branch whose regression test exercises only one side. Cover both sides of any branch the fix adds. If the justfile sets a coverage threshold, never lower it or add an exclusion to reach it.

5. **Re-verify through review** — for a larger code change, delegate to `reviewer`; otherwise the main session re-runs the gates and reviews the diff. It runs the gates and returns the verbatim output with `VERDICT: GREEN` or `VERDICT: RED`. On RED, pass the `## Required Fixes` list verbatim back to `implementer` and re-verify. This sits under the same 5-round cap as `/review-loop`.

6. **Regress-proof** — confirm a test exists that would have caught this. If not, the implementer writes it, and **watches it fail against the original defect before accepting it**. A regression test never observed red proves only that it passes.

7. **Propose the commit, do not make it.** The fix and its regression test are uncommitted changes. The report names them by path, with a proposed Conventional Commits message in the form `type(scope): description` following `commit-and-pr.instructions.md`. Do not commit and do not create a branch: both need the user's explicit request (`git-safety.instructions.md`). Say what gates ran and that secret scanning is not configured yet.

8. **Record the root cause** — the orchestrating agent delegates to `memory-updater` with the root cause as a standing fact, not a narrative of the hunt. For example: "`useTypewriter` leaks its interval when `text` changes mid-run; the effect's cleanup was keyed on mount only, `src/hooks/useTypewriter.ts:31`." The memory-updater decides whether the fact is durable and skips it with a reason if not.

Constraints:

- Never delete, skip, or loosen a failing test to get green.
- Never fix a symptom when the root cause is reachable.
- Never apply two hypotheses at once.
- After 3 disproven hypotheses, stop and report everything ruled out.
- Never commit or create a branch without the user's explicit request.

Report with: the failure and its classification; the reproduced output, verbatim; the root cause at `path:line`; every hypothesis ruled out; the fix; and the gate output, verbatim.
