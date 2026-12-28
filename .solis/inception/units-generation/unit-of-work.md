# Units of work

One application, deployed as one process. The units are the plan's four tasks.

| Unit ID | Directory | Kind | Size | Owns |
|---|---|---|---|---|
| U1 | u1-settlement | library | L | `src/remit/settlement.py` and the small changes to `erp.py`, `case.py`, `razorpay.py`, `agreement.py` |
| U2 | u2-agents | library | M | `src/remit/records.py`, `src/remit/agents.py`, and the two lookups in `people.py` (FR2.7) |
| U3 | u3-screens | ui | L | `src/remit/web/`, the additions to `src/remit/api.py` and `people.py` |
| U4 | u4-demo | service | M | `src/remit/demo.py`, `src/remit/__main__.py`, the README section, the pictures |

## Assumptions & Open Questions

None.
