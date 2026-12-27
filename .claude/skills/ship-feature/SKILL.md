---
name: ship-feature
description: 'This skill should be used when the user asks to "build", "add", "implement", or "ship" a feature, or types /ship-feature. Covers running that request through the full agentic pipeline: plan, parallel research, implement with tests, review loop, consolidate to memory, and a proposed commit left for the user to approve. Do NOT use it for a change whose shape is already obvious and contained: a typo, a copy tweak, a one-line fix, a rename, or anything the user has already specified precisely enough to simply do. Six delegated stages have to buy decomposition or review that the change genuinely needs. When the code already exists and only the verdict is wanted, that is /review-loop; when something is broken and the cause is not yet understood, that is /fix-failure.'
argument-hint: 'Describe the feature to build'
---

# Ship a feature

Drive the request through the full pipeline. Follow `.github/instructions/orchestration.instructions.md` yourself: you own decomposition and orchestration, and delegate each stage to the roster agents.

Execute in order, without pausing between stages:

1. **Plan** — produce the spec: blast radius, complexity level, EARS requirements, and MUST/SHOULD/MUST NOT acceptance criteria. Record the baseline first: the current branch, the uncommitted changes, and whether the gates already pass. The repo has no Python code yet, so the baseline gate line is `no gates defined yet: design stage`. If it is Level 4, stop and report that it must be split into Level ≤3 specs.

2. **Research** — invoke the `researcher` subagent **once per question, all in a single parallel batch**. One narrow question each. Never merge questions into one researcher. Vendor API questions (the ERP's REST API, Razorpay Payment Links in test mode, Strands, MCP) must be answered from current vendor docs, not recall.

3. **Build** — delegate to `implementer` with the spec plus every research report pasted in full. The implementer writes the code **and its tests**. Group cohesive work into ONE stage; only split when tasks are independent enough that parallelism buys real speed.

   If two parallel stages share a contract — a type, a payload shape, a money field — define it in the spec first and paste it into both delegations. Money is always integer paise.

4. **Review** — for a larger code change, delegate to `reviewer`; otherwise the main session reviews the diff itself. It runs `just check`, `just typecheck` and `just test` and returns the verbatim output. On `VERDICT: RED`, pass the `## Required Fixes` list verbatim back to `implementer` and re-review immediately. Do not ask first. Hard cap: 5 rounds.

   Round 3 is a decision point. If the reviewer's `## Why this is not converging` diagnosis says the spec is wrong, escalate then — do not burn rounds 4 and 5.

5. **Consolidate** — on `VERDICT: GREEN`, delegate to `memory-updater` with what changed, what was decided, and what was learned.

6. **Propose the commit, do not make it** — nothing in this pipeline commits, pushes or creates a branch unless the user asks for that action in the current request. The final stage is a proposal:

   - **The file list.** Paste the explicit list of paths, taken from the implementer's and scribe's own reports rather than re-derived. A path in `git status` that is not on that list is a finding to report, not a file to include. Never `git add -A`; this tree routinely carries unrelated modified files.
   - **The branch.** Read it with `git rev-parse --abbrev-ref HEAD`. If it is `main`, say so: all work goes on a feature branch the user names or approves, and nothing is committed to `main` directly. Propose a branch name, but do not create it.
   - **The message.** A Conventional Commits message, `type(scope): description`, with the trailer from `commit-and-pr.instructions.md`.
   - **The gate results**, verbatim, and that secret scanning is not configured yet, so the reviewer checked the diff for secrets by reading it.

   The user approves the message and file list, or asks for the commit. Only then does a one-line `implementer` stage run `git add` on those paths and `git commit`. A GREEN verdict is not that request.

If the feature needs documentation, run `scribe` in parallel with `implementer`.

Track stages with a todo list. Report after each stage. **Do not push** — end with the decision you need from the user: approve the commit proposal, or ask for changes.
