Delegate to the `memory-updater` agent to consolidate the following into the project's knowledge graph.

**What to save:** $ARGUMENTS

**Instructions for memory-updater:**
1. Use `sequentialthinking` to decide if this is a durable fact worth storing (would a future session pay to rediscover it?).
2. Search the graph first (`C:/Users/Sudee/.claude/memory/memory.jsonl`) with `search_nodes` using a SHORT keyword such as `remit`, `invoice`, `payment`, `erp`, `razorpay`, `capability`, `registry`, `approval`, `paise`, or `mcp`. Never a long phrase.
3. If the entity already exists, use `add_observations`. If it's new, `create_entities` and wire it to the `remit` repo hub.
4. Follow the fixed ontology (Repo, Component, Capability, Feature, BugPattern, Investigation, Decision, Process, Config, Rule, Agent). Specs and registry entries go under Decision or Rule, citing `docs\superpowers\specs\2026-11-12-remit-design.md`.
5. Keep each observation atomic and under 250 characters, prefixed with today's date. Never store secrets, credentials, or real customer data.
6. If this fact is not durable (one-off status, something the code already says), skip it and say why.
