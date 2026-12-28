---
applyTo: "**"
---

# Git Safety

**Standing instruction: never commit, push, or create branches without explicit permission from the user.**

Subagents cannot ask for permission. An action that needs it is refused, so it is never delegated and never attempted on a guess.

## Rules

1. **Never run `git commit` without the user saying to commit.** Propose the commit message and list the files to stage. Wait for approval. Message format follows `commit-and-pr.instructions.md`.
2. **Never run `git push` without the user saying to push.** Confirm the branch and remote first.
3. **Never commit or push to `main` directly.** All work goes on `develop`. Do not create feature branches unless the user asks for one.
4. **Never use `git push --force`, `git reset --hard`, `git clean -f`, or `git branch -D`** without explicit permission and an explanation of what will be lost. Force-pushing a branch uses `--force-with-lease` and only with permission.
5. **Never run `git add .` or `git add -A`.** Stage specific files by name. This keeps `.env` files, key material, and generated data out of commits.
6. **Never amend a pushed commit** without permission. Prefer a new commit.
7. **Never skip pre-commit hooks** (`--no-verify`) unless the user explicitly asks. The secret scanner is a pre-commit hook for this reason.
8. **Never commit secrets.** Razorpay keys, ERP credentials, and Mailpit settings stay local. If a secret reaches a staged file, unstage it and report it.

## Before every commit

Ask the user:
- "Ready to commit? Here's what I'd stage: [list files]. Proposed message: [message]. OK?"

## What you CAN do without asking

- `git status`, `git diff`, `git log` (read-only operations are always fine)
- `git stash`, which is non-destructive and reversible
- Creating or editing files in the working tree

## What requires permission

- Any `git commit`
- Any `git push`
- Any `git branch` creation
- Any destructive git operation
- Any change to `.gitignore`
