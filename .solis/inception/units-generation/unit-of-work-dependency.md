# Unit dependencies

- U2 stays silent on an agreed offer and shares `agreement.py` with U1, so it is built on U1.
- U3 shows settlement, so it depends on U1.
- U4 starts everything, so it depends on U1, U2 and U3.
- U2 and U3 do not depend on each other. Boss asked for one agent at a time, so they are still built one after the other.

```yaml
units:
  - name: u1-settlement
    kind: library
    depends_on: []
  - name: u2-agents
    kind: library
    depends_on: [u1-settlement]
  - name: u3-screens
    kind: ui
    depends_on: [u1-settlement]
  - name: u4-demo
    kind: service
    depends_on: [u1-settlement, u2-agents, u3-screens]
```

## Assumptions & Open Questions

None.
