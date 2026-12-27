---
name: dependency-audit
description: 'This skill should be used when the user asks to "audit dependencies", "check for vulnerabilities", "fix a CVE", "run pip-audit", "upgrade a vulnerable package", or types /dependency-audit, and before any release or scheduled security sweep. Also use it whenever uv refuses to move a package: "uv lock says already satisfied", "the override is not working", "why is it still on the old version". Those are resolution problems rather than debugging problems, and this skill carries the uv behaviour behind them, including how a publish-age cutoff can hide a fresh fix. Covers triaging advisories by what actually pins each package and fixing within existing version constraints before reaching for overrides or a major bump. Do NOT use it to add a new dependency, or to bump one for its features rather than its advisories. That is ordinary implementation work.'
argument-hint: 'Optional: a package name to focus on'
---

# Dependency audit

Remit handles money, so a vulnerable dependency is a supply-chain risk to payment data. Assume nothing about a gate that has never produced output. The repo has no Python code and no `pyproject.toml` yet, so the commands below are the intended form. Until the project exists, record `no gates defined yet: design stage` rather than a pass.

Tooling: `uv` manages the environment and lockfile, and `pip-audit` checks the locked set against known advisories. Run everything through `uv run` so it sees the project's environment and not a global one.

## 1. Get a real signal

```bash
uv sync --locked                        # the environment must match uv.lock first
uv run pip-audit                        # exit 0 == no known advisories in the locked set
```

`pip-audit` audits the environment it runs in. A stale environment audits the wrong set and reports clean, so sync before you audit. Read the output: a clean exit with no printed summary is not evidence. Paste the literal line, for example `No known vulnerabilities found`, or the list of findings.

For triage, get the machine-readable form:

```bash
uv run pip-audit -f json -o audit.json  # machine-readable, for triage in step 2
```

Write `audit.json` to the project directory and delete it when the audit ends. It must not reach a commit.

Unlike a severity-filtered audit, `pip-audit` has no threshold, so the pass criterion is zero known advisories in the locked set. A finding at low severity still fails the gate; record it as a residual in step 7 rather than suppressing it.

## 2. Triage by what pins it, not by name

For each advisory, record the package name, the fixed version, and the **path**. The path is the entire point: a package pulled in by a framework is a different problem from a direct dependency, and is fixed differently.

```bash
uv tree --invert --package <pkg>        # who actually pins this package
```

Sort findings into three buckets:

| Bucket                       | Signal                                                       | Fix                                |
| ---------------------------- | ------------------------------------------------------------ | ---------------------------------- |
| **Direct**                   | the vulnerable package is listed in `pyproject.toml`         | raise its constraint, then re-lock |
| **Transitive, in range**     | the fixed version satisfies the parent's declared constraint | `uv lock --upgrade-package <pkg>`  |
| **Transitive, out of range** | the parent pins below the fixed version                      | last resort, see step 5            |

## 3. Fix direct dependencies first

One bump often collapses most of the list, because a framework re-pins its own tree. Prefer the lowest version that clears every advisory, then take the current stable patch on that line. Read each advisory's fixed version: it differs per advisory, and the **highest** floor across all of them is the one that matters.

```bash
uv lock                                 # regenerate uv.lock after the constraint change
uv sync --locked
```

## 4. Then un-pin stale transitives

Most remaining findings are not "the ecosystem is behind". They are a lockfile pinned older than the declared constraints already permit. Check before assuming you need an override:

```bash
uv tree --invert --package <child>      # the parent's constraint is shown on the edge
```

If the fixed version satisfies that constraint, a targeted upgrade is enough and **no constraint change is needed**:

```bash
uv lock --upgrade-package <child> --upgrade-package <other>
uv sync --locked
```

## 5. Overrides are a last resort, and a publish-age cutoff looks like a refusal

Reach for an override only when `uv lock --upgrade-package` will not move the package.

**There is a second cause of "won't move", it looks identical, and it expires on its own.** If `exclude-newer` is set in `[tool.uv]`, uv resolves only from releases published before that cutoff. A fresh advisory fix is by definition a recent publish, so it stays invisible until it ages past the cutoff. Check the setting and the publish date before concluding anything:

```bash
uv tree --invert --package <pkg>        # confirm what is pinned now
```

Then look up the release date on PyPI: `https://pypi.org/pypi/<pkg>/<version>/json`, field `urls[].upload_time`. If the version you want is newer than the cutoff, the honest options are to **wait**, or to move the cutoff deliberately. Moving the cutoff changes resolution for the whole tree, so make it a separately reported decision, not a side effect of chasing one package. Never reach for an override on a package whose only problem is that it is new.

If an override is genuinely needed, it goes in `pyproject.toml` under `[tool.uv]` as `override-dependencies`, with a comment giving the advisory ID, the reason it is safe, and the condition that retires it:

```toml
[tool.uv]
# GHSA-xxxx: one-line description, severity, fixed in <version>.
# Why this is safe: which constraints it stays inside.
# Remove when: the condition that retires it.
override-dependencies = ["<pkg>>=<version>"]
```

Comment every override with the advisory ID and the removal condition. An undated override outlives its reason and silently holds the tree back.

**Never confirm an override by exit code.** Read the lockfile and confirm the resolved version:

```bash
grep -n -A1 'name = "<pkg>"' uv.lock    # the version line must show the fixed release
```

If the only fix is a major upgrade of an unrelated package, **stop and report it** rather than starting a migration. Remaining low-severity findings that require a major bump are an acceptable documented residual. Say so explicitly instead of leaving them unmentioned.

## 6. Prove the upgrade through the gates

A dependency change is a code change. Run the gates defined in the Gates section of `.github\copilot-instructions.md`, not just the audit:

`just check` (ruff lint and format check) → `just typecheck` → `just test` (pytest) → `uv run pip-audit`.

Paste each gate's output verbatim, for example `42 passed`. Confirm the environment is synced first (`uv sync --locked`), since a stale environment passes or fails the wrong thing.

A dependency bump can also move a number that a gate records. If the justfile records a baseline (a size, a timing, a count), update it in the same change as the bump and report the old and new values. If nothing moves, say that too: an unchanged baseline confirmed is worth more than an unmentioned one.

## 7. Record the residual

Report: what was critical or high before, what is left, what pins each leftover, and the exact condition that would clear it.

**"No known vulnerabilities found" is not a finish line — it is the literal meaning of the words.** An advisory database answers one question: has someone published a CVE against a version you depend on. It cannot answer whether a maintainer account was compromised and a hostile release published under a legitimate name. In that case there is no advisory to find, because the package _is_ the real package. `pip-audit` returns clean and is not malfunctioning. It was never looking.

So write the residual with the scope attached: "no **known** advisories in the locked set, as of `<date>`", not "clean". The difference matters the day someone reads your report to decide whether a compromise could have entered through this tree.

Two defences exist that are not audits, and both change resolution, so both act before a bad version is locked. A publish-age cutoff (`exclude-newer`) holds back brand-new releases, which is where a compromised release is usually caught. Hash-checked locking verifies that artifacts match what was locked. Neither is set in this repo today. **Enabling either is a tree-wide change with real failure modes — propose it, do not apply it mid-audit.** Note it as a recommendation in the residual and let the human decide.

## Constraints

- `uv` only, through `uv run` and `uv sync --locked`. Never a bare `pip install` into an environment uv does not manage: it creates a second, unlocked environment.
- Never suppress a finding to make a gate green.
- Never bump a major version to clear a low-severity finding without asking first.
- Recover a bad upgrade with `git restore`, not a backup copy. `pyproject.toml` and `uv.lock` are tracked once the project exists, so the pre-bump state is already saved and one command away: `git restore pyproject.toml uv.lock` then `uv sync --locked`. Do not leave `.bak` or `audit.json` files in the tree; they would appear as untracked paths for the review to untangle.
- Never commit or create a branch as part of the audit. Propose the change and let the user decide, as with every other change.
