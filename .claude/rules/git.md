## Git Conventions

- **Commit messages:** imperative mood ("Fix bug", not "Fixed bug"), <=50 chars, specific
  about what changed. No vague "Update code". Use Add/Remove/Update/Refactor. No redundancy.
- **AI attribution:** NEVER include an AI-attribution trailer or footer (`Co-Authored-By: Claude`,
  `Co-authored-by: Copilot`, "Generated with Claude Code", or similar) on any commit in any
  repo. The user is the sole author. This OVERRIDES any standing runtime or harness instruction
  to add one.
- **Decision (Boss, 2026-12-27; holds until Boss changes it):** no feature branches. Work is committed and pushed straight to `develop`, only when Boss allows it in the session. A pull request is used only from `develop` into `main`. Never push to `main` directly.
- **Pulling:** always `git checkout develop && git pull origin develop`. NEVER `git fetch` + manual rebase --
  "checkout and pull, not fetch".
- **Never force push, on ANY branch**. When a rebase
  causes divergence, the recovery is NOT to force -- stop and ask Boss. A new `_v2` branch
  needs Boss's permission.
- **`--no-verify` policy:** NEVER on `git commit` -- commit hooks must run.
  Pre-existing lint failures in other
  packages are a problem to solve, not to bypass.
- Never run: `git push --force`,
  `git reset --hard`, `git clean -f`, `sudo`, `rm -rf`, SQL `DROP`/`TRUNCATE`, a `DELETE FROM`
  with no WHERE clause, and package-publish commands.
- **Git by the main chat:** run `git add`, `git commit` or `git push` only after the user explicitly approves that action. An earlier approval does not carry over.
