---
description: "Use when building or modifying Strands agents, streaming callbacks, MCP tool wiring, or promoting an agent from one agent folder to another (no fixed tiers)."
paths: ["**/*agent*.py", "**/*_prompts.py", "**/tools/**/*.py"]
---

# Agent Development Patterns

## Promotion Checklist
WHEN promoting changes from one agent to another (no fixed tiers — confirm source and target with the user first):
1. Verify all tests pass in source agent
2. Copy streaming overrides + tools + prompts
3. Update environment config with correct URLs

## Common Pitfalls (Verified Bug Patterns)

### 1. `MCPClient` is a SYNC context manager — do NOT use `async with`
Verified against the installed SDK: strands-agents 1.45.0,
`strands/tools/mcp/mcp_client.py`. `MCPClient` defines `__enter__` at line 179 and `__exit__`
at line 187, and defines NO `__aenter__`/`__aexit__` anywhere in the file. Its docstring notes
the connection runs on a background thread, so it does not block the event loop. `with
mcp_client:` is therefore correct, and `async with mcp_client:` / `await
mcp_client.__aenter__()` raises at runtime.
```python
# ❌ WRONG — MCPClient has no __aenter__, this raises at runtime
mcp_client = MCPClient(...)
async with mcp_client:
    tools = mcp_client.list_tools_sync()
    agent = cls(event=event, model=model, tools=tools, ...)
    return await agent(user_input)

# ✅ CORRECT — MCPClient is a sync context manager (runs on a background thread)
mcp_client = MCPClient(...)
with mcp_client:
    tools = mcp_client.list_tools_sync()
    agent = cls(event=event, model=model, tools=tools, ...)
    result = agent(user_input)
```
If the SDK is ever upgraded, re-verify `__aenter__`/`__aexit__` presence before changing this
back — do not assume async support without checking the installed version.

### 2. System prompt inline in agent class
```python
# ❌ DON'T — blocks reuse, hard to iterate on prompts
class OrderAgent(Agent):
    SYSTEM_PROMPT = "You are the order agent...\n(200 lines)"

# ✅ DO — separate file
# order_agent_prompts.py
ORDER_SYSTEM_PROMPT = """You are the order agent...
(200 lines)"""

# order_agent.py
from .order_agent_prompts import ORDER_SYSTEM_PROMPT
class OrderAgent(Agent):
    SYSTEM_PROMPT = ORDER_SYSTEM_PROMPT
```

### 5. Hardcoded env values
Never use hardcoded URLs. This ensures env boundary compliance.

## Adding a New Tool (Workflow)
1. Define the tool function in `<agent>/src/tools/<tool_name>.py`
2. Add to agent's `tools=[...]` list
4. Add pytest with configuration reads mocked
5. If promoting to another agent → copy all 3 changes (tool file, `tools=[...]` entry, test) to the target agent.
