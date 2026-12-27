---
name: new-strands-agent
description: Scaffolding checklist for creating a brand-new Strands agent from scratch (prompts, naming). Use when the user wants to build a new agent that doesn't exist yet. Not for moving an existing agent from one agent folder to another (use promote-agent — no fixed tiers), and not for running tests/lint (use run-repo-tests).
---

# New Strands Agent

Checklist for scaffolding a new agent.

## Ask First

New agent = new dependency surface and may later need promotion to another agent folder.
Confirm scope with the user before writing code: which agent folder it starts in
(there are no fixed tiers — confirm with the user which is the right starting point), what
tools/MCP servers it needs, and whether it touches the project's shared packages.

## Required Structure

5. **System prompts go in a separate `*_prompts.py` file.** Never inline prompt strings in
   the agent class.

6. **Temperature 0.0 for classifier/routing agents.** Any agent whose job is to route or
   classify (not generate free-form user-facing text) must use `temperature=0.0`.

## Naming Convention

- Agent folder and class name match: folder `order-agent/` → class `OrderAgent`.
- Files: snake_case (`order_agent.py`, `order_agent_prompts.py`).
- Classes: PascalCase.

## Coding Standards (apply to the new agent like any other Python code)

- 100% type hint coverage on all functions.
- `async def` for all DB queries, LLM calls, network requests — never block the event loop.
- Specific exception handling; log errors, never leak stack traces; never bare
  `except Exception` without logging.
- Tests co-located in `app/tests/` (or the agent-layer equivalent), pytest +
  pytest-asyncio, configuration reads mocked in every test.

## Never Do

- Never duplicate code from the project's shared packages — import it. If something
  you need isn't there yet, that's a shared-library change: confirm impact radius with the
  user first (per workspace safety boundaries), don't fork a local copy.
- Promoting it to another agent is a separate step (see the `promote-agent` skill).

## After Scaffolding

Run the new agent's tests via the `run-repo-tests` skill.
