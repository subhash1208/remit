---
name: promote-agent
description: Walks the promotion procedure for moving already-built changes from a source Strands agent to a target agent (no fixed tiers, confirm both with the user). Use when the user wants to ship already-built agent changes from one agent folder to another toward production — this is the authoritative promotion procedure; the default session under the orchestration rules should use it rather than re-deriving promotion steps. Not for running tests/lint (use run-repo-tests) and not for creating a brand-new agent from scratch (use new-strands-agent).
---

# Promote Agent

Moves changes from a source agent to a target agent.

## No Fixed Tiers

There is no fixed tier assignment. Whichever agent holds the latest code is
tested and then shipped to production. The older `experiment -> latest -> stable` model is
OBSOLETE — no agent is permanently pinned to a tier.

## Hard Rule — Ask First

Promotion spans multiple agents by definition. Per the workspace working agreement, **confirm
with the user before proceeding** — this counts as "changes affecting multiple agents." State
which agent you're promoting FROM and which agent you're promoting TO, and what specifically
is moving, before making any edit.

## Promotion Checklist

1. **Verify all tests pass in the source agent.** Use the `run-repo-tests` skill.
2. **Copy streaming overrides + tools + prompts** from source agent to target agent:
   - Assigned tools / MCP tool wiring.
   - System prompts (must live in `*_prompts.py`, never inline — carry the file over, don't
     inline it during the copy).
3. **Update the deployment environment config** with correct environment URLs for the target agent.
   Never point a non-production config at a production URL.
7. Only after the checks above pass, open the PR into the target agent following the repo's normal branch
   flow (`feature/<description>`, cut from the deployment base, PR into deployment
   base then `master`). Never push directly to `main`/`master`.

## Naming Reminder

Class name matches the agent folder: `order-agent/` → `OrderAgent`. When copying prompts
and overrides between agents, rename classes/files to match the target folder — don't leave
source-agent naming behind.
