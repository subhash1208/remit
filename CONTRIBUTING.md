# Contributing to Remit

Thanks for helping. Read `AGENTS.md` first; it holds the hard rules (integer paise money, synthetic data only, Razorpay test mode, Mailpit for mail, no secrets in the repo).

## Branching

Three branches only:

- `feat/bill-rooms`: the one development branch. All work happens here.
- `develop`: staging. Finished, checked work arrives by pull request from the development branch.
- `main`: the default branch. It changes only by pull request from `develop`.

Never push to `develop` or `main` directly. Other branches are created only when the user asks for one (see the git-safety rule in `.claude/rules/git-safety.md`).

## Commit messages

Use Conventional Commits with a scope:

```
type(scope): description
```

- `type`: `feat`, `fix`, `docs`, `chore`, `refactor`, `test`, `ci`, `perf`, `build`.
- `scope`: the area touched, such as `ledger`, `registry`, `mcp`, `razorpay`, `ci`, `docs`.
- `description`: imperative, lowercase, no trailing period.

Examples:

```
feat(ledger): record paise-denominated settlement entries
fix(razorpay): reject non-test keys at startup
docs(spec): clarify approval budget for payment links
```

## Pull request flow

1. Open an issue or confirm the work is planned in `docs/superpowers/specs/`.
2. Make the change on a branch. Keep it to one concern.
3. Run the gates locally and paste the verbatim output into the PR:
   ```
   just check
   just typecheck
   just test
   ```
4. Open a PR using the template in `.github/PULL_REQUEST_TEMPLATE.md`.
5. A reviewer returns `VERDICT: GREEN` or `VERDICT: RED`. Address every finding. Review rounds are capped at 5.
6. Merge only when all gates are green and the owner has approved (`.github/CODEOWNERS`).

## Review gates

A PR is mergeable when:

- [ ] `just check`, `just typecheck`, and `just test` pass, with output shown.
- [ ] `gitleaks` (pre-commit and CI) reports no findings.
- [ ] New behavior has tests. Money math uses integer paise and is tested for rounding.
- [ ] No real data, no `rzp_live_*` keys, and no mail sent outside Mailpit.
- [ ] Spec changes are reflected in `docs/superpowers/specs/`.
- [ ] Approval and ledger rules remain enforced in server code.

## Local setup

```
just check     # lint and format check
just test      # pytest
```

Install the pre-commit hooks once:

```
pre-commit install
```

The justfile recipes run the ruff, mypy and pytest gates through `uv`.

## Checks and hooks

Install once with `just hooks` (runs `uv run pre-commit install`). Hooks run in three stages:

- `pre-commit`: whitespace and hygiene, TOML and YAML checks, ruff lint and format, gitleaks.
- `commit-msg`: Conventional Commit message check.
- `pre-push`: `mypy src` and `pytest`.

CI (`.github/workflows/ci.yml`) runs lint (including ruff's `S` security rules) and typecheck on Ubuntu, tests on Ubuntu and Windows, browser tests in Chromium, Firefox and WebKit, gitleaks over full history, a `rzp_live_` guard, and a dependency audit. CodeQL (`codeql.yml`) and the PR-title check (`pr-title.yml`) run as separate workflows. CodeQL is skipped while the repository is private.

Required status check for branch protection on `main`: **`ci-ok`**. It passes only when every CI job succeeds. Also recommended: require the **`conventional title`** check (the display name of the `conventional-title` job in `pr-title.yml`) next to `ci-ok`. Squash merges use the PR title as the commit subject, so the title check must gate the merge too.

Pins bumped by hand: `GITLEAKS_VERSION` and the `pip-audit` pin (in `ci.yml` and the `justfile`). Dependabot does not track them. Dependabot does bump the pre-commit revs, so after any bump check two matches: the ruff rev in `.pre-commit-config.yaml` equals the ruff version in `uv.lock`, and the gitleaks rev equals `GITLEAKS_VERSION`.

Run everything locally with `just ci`.

Use the issue forms in `.github/ISSUE_TEMPLATE/` (bug report, feature request). Label with `bug`, `enhancement`, and a priority `P0` to `P3`.

## Code style

Python code is formatted and linted by `ruff`. Types are checked by the type checker named in the justfile. Run `just check` before pushing.

## Questions

Open an issue with the `question` label.
