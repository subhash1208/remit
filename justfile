# Remit task runner. Install: https://github.com/casey/just
#
# The Python gates (ruff, mypy, pytest) run through uv.

set windows-shell := ["powershell.exe", "-NoLogo", "-Command"]

default:
    @just --list

# Lint and format check (ruff). Run before every push.
check: lint

lint:
    uv lock --check
    uv run ruff check .
    uv run ruff format --check .

# Type check (mypy).
typecheck:
    uv run mypy src

# Unit and property tests (pytest).
test *args:
    uv run pytest -q --color=no {{args}}

# Everything CI runs, locally.
ci: check typecheck test audit

# Format in place.
fmt:
    uv run ruff format .
    uv run ruff check --fix .

# Dependency vulnerability audit of the locked dependencies (pip-audit, pinned by hand, run via uvx; see CONTRIBUTING.md).
audit:
    uv export --frozen --no-hashes --no-emit-project -o .venv/requirements-audit.txt
    uvx pip-audit==2.10.1 -r .venv/requirements-audit.txt

# Install the git hooks (pre-commit, commit-msg, pre-push).
hooks:
    uv run pre-commit install

# Secret scan of the working tree (same config as pre-commit).
secrets:
    gitleaks detect --source . --config .gitleaks.toml --no-git --redact

# Start Copilot with the default agent (orchestration rules apply via .github/instructions).
chat:
    copilot
