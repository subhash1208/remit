# Remit task runner. Install: https://github.com/casey/just
#
# The Python gates (ruff, mypy, pytest) run through uv once pyproject.toml is present.

set windows-shell := ["powershell.exe", "-NoLogo", "-Command"]

default:
    @just --list

# Lint and format check (ruff). Run before every push.
check: lint

lint:
    @if (Test-Path pyproject.toml) { uv run ruff check . ; uv run ruff format --check . } else { echo "no pyproject.toml yet; lint skipped" }

# Type check (mypy). Switch to pyright here if the project chooses it.
typecheck:
    @if (Test-Path pyproject.toml) { uv run mypy src } else { echo "no pyproject.toml yet; typecheck skipped" }

# Unit and integration tests (pytest).
test *args:
    @if (Test-Path pyproject.toml) { uv run pytest {{args}} } else { echo "no pyproject.toml yet; tests skipped" }

# Format in place.
fmt:
    @if (Test-Path pyproject.toml) { uv run ruff format . ; uv run ruff check --fix . } else { echo "no pyproject.toml yet; fmt skipped" }

# Dependency vulnerability audit.
audit:
    @if (Test-Path pyproject.toml) { uv run pip-audit } else { echo "no pyproject.toml yet; audit skipped" }

# Secret scan of the working tree (same config as pre-commit).
secrets:
    gitleaks detect --source . --config .gitleaks.toml --no-git --redact

# Start Copilot with the default agent (orchestration rules apply via .github/instructions).
chat:
    copilot
