# Build

- Install: `uv sync --frozen`
- Package: `uv build --wheel --offline`
- Run the demo: `uv run python -m remit` (REMIT_HOST, PORT and REMIT_ORIGIN change the address)
- Browser tests need Chromium: `/opt/pw-browsers/chromium`, or the path in `REMIT_CHROMIUM`. Without one they skip and say so.
- Trouble: a write answered 403 means the address in the browser is not `REMIT_ORIGIN`.
