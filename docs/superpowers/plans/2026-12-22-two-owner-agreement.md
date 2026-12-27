# Two-owner agreement: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A seller and a buyer agree on one amount for a stuck bill, inside limits the server enforces, with both owners' approvals saved in a record nobody can edit.

**Architecture:** One new module, `src/remit/agreement.py`. Every fact (limit set, offer made, offer refused, approval, rejection) is a row in one append-only SQLite table. An offer's status is worked out from those rows and never stored. The seller's bill is read through the existing `ErpAdapter`.

**Tech stack:** Python 3.13, standard library `sqlite3`, pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-22-bill-rooms-design.md` sections 7, 10 (R1, R4) and 11 step 1; `docs/superpowers/specs/2026-11-12-remit-design.md` section 6.3.

## Global constraints

- Money is integer paise through `remit.money.Money`. No `float`, no `Decimal`.
- Synthetic data only.
- `uv run mypy src` is strict: public functions typed, no bare `Any`.
- Only the tester writes files under `tests/`. The implementer writes everything else.
- No `git add`, commit, push or branch. Leave edits uncommitted and report the paths. Proposed message for the whole plan: `feat(core): add two-owner agreement on a bill`.
- Write files with the file tools, never through the shell.
- An offer stays open for 7 days (spec section 7, rule 8).

## Out of scope, and where it goes

- Creating the payment link, and the `APPROVED -> EXECUTING` claim: the web flow plan (spec step 3). It must re-check that the agreed offer still matches the bill.
- Logging in, and deciding who belongs to a bill: the room service plan (step 2). It builds the `Member` from the login. Nothing else may build one.
- Chat, including R5: step 2. This module has no input for chat text.
- Payments Razorpay has captured but the ERP has not recorded: step 5. Until then the module reads the ERP's outstanding amount only, marked with a `shortcut:` comment.

## Review focus

1. Both owners press Approve at the same moment: one agreement, one approval each. (Task 2)
2. The server restarts between the two approvals: the first approval is still there. (Task 2)
3. A new offer arrives while an owner is reading the old one: approving the old one is refused. (Task 2)
4. The bill changes after one side approved: the second approval is refused as out of date. (Task 2)
5. A reason contains quotes, SQL or Telugu text: it is saved and returned exactly. (Task 1)

## Files

- Create `src/remit/agreement.py`: members, limits, offers, approvals, record.
- Create `examples/settle_bill.py`: prints the bill 101 story.
- Create `tests/test_agreement.py`.

---

### Task 1: Limits, offers and the private record

**Files:** Create `src/remit/agreement.py`. Test: `tests/test_agreement.py`.

**Interfaces**

Consumes: `Money`; `ErpAdapter.get_invoice(invoice_id) -> Invoice` (`outstanding_amount`, `modified`, `docstatus`); `InvalidRequestError`, `PermissionDeniedError`, `require_text`, `require_money`, `read_clock` from `remit.errors`.

Produces:

```python
OFFER_LIFETIME = timedelta(days=7)

class Side(StrEnum): SELLER, BUYER
class Role(StrEnum): OWNER, AGENT
class OfferStatus(StrEnum): OPEN, AGREED, REJECTED, REPLACED, EXPIRED
class EventKind(StrEnum): LIMIT_SET, OFFERED, REFUSED, APPROVED, REJECTED

class OverLimitError(Exception): ...

@dataclass(frozen=True)
class Member:            # one person or agent on ONE bill
    bill_id: str
    side: Side
    role: Role
    id: str

@dataclass(frozen=True)
class Terms:
    paid_earlier: Money = Money(0)
    bank_reference: str = ""
    taken_off: Money = Money(0)
    reason: str = ""

@dataclass(frozen=True)
class Offer:
    id: int
    bill_id: str
    outstanding: Money       # the bill when the offer was made
    terms: Terms
    to_pay: Money            # outstanding - paid_earlier - taken_off
    made_by: Side
    expires_at: datetime
    status: OfferStatus
    approved_by: frozenset[Side]

@dataclass(frozen=True)
class Event:
    at: datetime
    kind: EventKind
    side: Side
    role: Role
    actor_id: str
    offer_id: int | None
    amount: Money | None     # the limit, or the offer's to_pay

class Agreements:
    def __init__(self, path: Path, *, erp: ErpAdapter, clock: Callable[[], datetime]) -> None
    def set_limit(self, member: Member, amount: Money) -> None
    def offer(self, member: Member, terms: Terms) -> Offer
    def current(self, member: Member) -> Offer | None
    def history(self, member: Member) -> tuple[Event, ...]
```

**Rules**

- A limit is the seller's lowest `to_pay` or the buyer's highest `to_pay`. The limit itself is allowed. Only an owner sets it, for their own side; the newest one counts.
- An agent with no limit set may not offer (`OverLimitError`). Owners are not bound by the limit.
- A refused offer saves a private `REFUSED` event, then raises `OverLimitError`. The message never contains the limit.
- `history` returns shared events plus the caller's own private ones. `LIMIT_SET` and `REFUSED` are private to the side that caused them.
- `offer` raises `InvalidRequestError` when: the bill is not submitted; `paid_earlier + taken_off` is more than the outstanding amount; `paid_earlier` is above zero with a blank `bank_reference`; `taken_off` is above zero with a blank `reason`; `bank_reference` is over 64 characters; `reason` is over 500 characters.
- `to_pay` of zero is allowed: the bill may turn out to be fully paid.
- A new offer replaces an open one.

**Storage**

```sql
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL,
    side TEXT NOT NULL, role TEXT NOT NULL, actor_id TEXT NOT NULL,
    private INTEGER NOT NULL, offer_id INTEGER, body TEXT NOT NULL
) STRICT;
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
    BEGIN SELECT RAISE(ABORT, 'the record cannot be edited'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
    BEGIN SELECT RAISE(ABORT, 'the record cannot be deleted'); END;
```

`body` is JSON with amounts as integer paise. An `OFFERED` event's `seq` is the offer id. Open one connection per call and close it. Each write runs in one `BEGIN IMMEDIATE` transaction with a 10-second busy timeout. Read the ERP and the clock before opening the transaction, so a slow ERP never holds the lock.

- [ ] **Step 1 (tester): write the failing tests.** Fixtures: bill `BILL-101` with ₹48,000 outstanding in a `StandInErp`, a database in `tmp_path`, and one owner and one agent per side. `FOUND_AND_DAMAGED = Terms(Money(30_000_00), "UTR-TEST-1", Money(3_000_00), "One box arrived damaged")`.

| Test | Asserts |
|---|---|
| `test_offer_leaves_fifteen_thousand_to_pay` | `to_pay == Money(15_000_00)`, `status is OPEN`, `approved_by == frozenset()`, `expires_at == NOW + timedelta(days=7)` |
| `test_seller_agent_may_offer_exactly_the_limit` | limit ₹15,000: the offer is made |
| `test_seller_agent_is_refused_below_the_limit` | limit ₹15,000.01: `OverLimitError`, `current()` is `None`, no digits of the limit in the message |
| `test_buyer_agent_is_refused_above_the_limit` | buyer limit ₹14,999.99: `OverLimitError` |
| `test_agent_without_a_limit_cannot_offer` | `OverLimitError` |
| `test_owner_may_offer_past_the_limit` | the offer is made |
| `test_agent_cannot_set_a_limit` | `PermissionDeniedError` |
| `test_newest_limit_counts` | raise the limit, then the same offer is refused |
| `test_other_side_never_sees_a_limit_or_a_refusal` (R4) | the buyer's `history()` is empty; the seller's kinds are `[LIMIT_SET, REFUSED]` |
| `test_member_of_another_bill_sees_nothing` | `current()` is `None` and `history()` is `()` |
| `test_bad_terms_are_refused` (parametrised over each `InvalidRequestError` rule) | `InvalidRequestError`, and `history()` unchanged |
| `test_fully_paid_bill_leaves_zero_to_pay` | `paid_earlier` ₹48,000: `to_pay == Money(0)` |
| `test_reason_text_is_kept_exactly` | `"'); DROP TABLE events;-- పెట్టె పాడైంది"` comes back equal |
| `test_record_cannot_be_edited_or_deleted` | raw `UPDATE` and `DELETE` each raise `sqlite3.IntegrityError` |

- [ ] **Step 2:** `uv run pytest tests/test_agreement.py -q --color=no`. Expected: `ModuleNotFoundError: No module named 'remit.agreement'`.
- [ ] **Step 3 (implementer):** write the module to the interface and rules above.
- [ ] **Step 4:** run the same command. Expected: all pass. Then `uv run mypy src` prints `Success: no issues found`.

---

### Task 2: Two approvals

**Files:** Modify `src/remit/agreement.py`. Test: `tests/test_agreement.py`.

**Interfaces**

Consumes: everything from Task 1; `race` and `Clock` from `tests/conftest.py`.

Produces:

```python
class OfferClosedError(Exception):   # .status: OfferStatus
class StaleOfferError(Exception): ...
class AlreadyAgreedError(Exception): ...

    # on Agreements
    def approve(self, member: Member, offer_id: int) -> Offer
    def reject(self, member: Member, offer_id: int) -> Offer
```

**Rules**

- Only an owner may approve or reject (`PermissionDeniedError` for an agent).
- An offer id that is not on the member's own bill raises `InvalidRequestError`.
- Status, first match wins: `REJECTED` if either owner rejected; `REPLACED` if the bill has a newer offer; `AGREED` if both sides approved; `EXPIRED` if the time is at or past `expires_at`; otherwise `OPEN`.
- `approve` and `reject` on an offer that is not open raise `OfferClosedError`, with one exception: approving again from a side that already approved returns the offer and saves nothing new.
- `approve` raises `StaleOfferError`, and saves nothing, when the bill's `outstanding_amount`, `modified` or `docstatus` differs from when the offer was made.
- `offer` raises `AlreadyAgreedError` while an agreed offer still matches the bill. If the bill has changed since, a new offer is allowed and replaces it.
- An owner's own offer is not an approval. They still press Approve.

- [ ] **Step 1 (tester): write the failing tests.**

| Test | Asserts |
|---|---|
| `test_both_owners_agree` (R1; both orders) | after one approval `OPEN`; after two `AGREED`, `to_pay == Money(15_000_00)`, `approved_by == {SELLER, BUYER}` |
| `test_agent_cannot_approve_or_reject` (each side) | `PermissionDeniedError`, status still `OPEN` |
| `test_one_side_cannot_approve_for_both` | two different seller owners approve: still `OPEN` |
| `test_double_tap_saves_one_approval` | the same owner twice: one `APPROVED` event |
| `test_offer_from_another_bill_cannot_be_approved` | `InvalidRequestError` |
| `test_rejected_offer_cannot_be_approved` | `OfferClosedError` with `status is REJECTED` |
| `test_replaced_offer_cannot_be_approved` | `OfferClosedError` with `status is REPLACED`; the new offer has no approvals |
| `test_offer_expires_after_seven_days` | one microsecond before: approval works; exactly at `expires_at`: `OfferClosedError` with `status is EXPIRED` |
| `test_changed_bill_makes_the_offer_stale` | record a ₹1,000 payment in the ERP after the first approval: `StaleOfferError`, one `APPROVED` event |
| `test_agreed_deal_cannot_be_replaced_quietly` | `AlreadyAgreedError`; after the bill changes, a new offer is made |
| `test_first_approval_survives_a_restart` | a second `Agreements` on the same file completes the agreement |
| `test_owners_approving_together_make_one_agreement` | `race(2, ...)`: no exceptions, `AGREED`, two `APPROVED` events |
| `test_record_names_who_approved_and_when` | each `APPROVED` event has the right `actor_id`, `side` and `at` |

- [ ] **Step 2:** `uv run pytest tests/test_agreement.py -q --color=no`. Expected: the new tests fail with `AttributeError` or `ImportError`; Task 1's tests are unaffected once the import resolves.
- [ ] **Step 3 (implementer):** add the errors and the two methods. Check status and insert the event inside the same transaction.
- [ ] **Step 4:** run the same command. Expected: all pass.

---

### Task 3: See it work, then the full checks

**Files:** Create `examples/settle_bill.py`.

- [ ] **Step 1 (implementer):** write the script using only the public interface, a `StandInErp` and a temporary folder. It must print exactly:

```text
Bill 101: INR 48,000.00 unpaid
Buyer's message asks for INR 5,000.00. Seller's agent tries it: refused by the server
Seller's agent offers: INR 30,000.00 already paid, INR 3,000.00 off, INR 15,000.00 to pay
Kiran approves. Waiting for the buyer
Meera approves. Agreed: INR 15,000.00
```

- [ ] **Step 2:** `uv run python examples/settle_bill.py`. Expected: the text above.
- [ ] **Step 3:** run the full gates, in order, and report the output word for word:

```text
uv lock --check
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q --color=no
```

- [ ] **Step 4 (reviewer):** one independent review of the whole change against this plan and spec section 7. Fix every finding, minor ones included, then run Step 3 again.
