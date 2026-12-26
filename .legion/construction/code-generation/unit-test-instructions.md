# Unit tests

- Setup: none beyond `uv sync --frozen`. pytest and hypothesis are in the lock file.
- Settlement: `uv run pytest tests/test_settlement.py -q --color=no`
- Agents: `uv run pytest tests/test_agents.py -q --color=no`
- Screens: `uv run pytest tests/test_web.py tests/test_api.py tests/test_api_edges.py tests/test_api_body.py -q --color=no`
- Demo: `uv run pytest tests/test_demo.py -q --color=no`
- Coverage: 80% of lines in the new Python files, measured by Build and Test on the full suite.
- Mocking: only the ERP, Razorpay and the clock, through the repo's own simulators. No network, no sleeps, `tmp_path` databases.
- Data: made-up companies only (Kiran Traders, Anand Stores).
