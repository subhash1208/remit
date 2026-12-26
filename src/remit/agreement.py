"""Two owners agree one amount for a bill, recorded in an append-only SQLite table."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import cast

from remit.erp import DocStatus, ErpAdapter, Invoice
from remit.errors import (
    InvalidRequestError,
    PermissionDeniedError,
    read_clock,
    require_money,
    require_text,
)
from remit.money import Money
from remit.store import append_only, transaction

OFFER_LIFETIME = timedelta(days=7)
_MAX_BANK_REFERENCE = 64
_MAX_REASON = 500
_NO_MONEY = Money(0)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        bill_id TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL,
        side TEXT NOT NULL, role TEXT NOT NULL, actor_id TEXT NOT NULL,
        private INTEGER NOT NULL, offer_id INTEGER, body TEXT NOT NULL
    ) STRICT""",
    "CREATE INDEX IF NOT EXISTS events_bill ON events (bill_id)",
    "CREATE INDEX IF NOT EXISTS events_offer ON events (offer_id)",
    *append_only("events"),
)

# The one rule for what a side may see on a bill.
_VISIBLE = "bill_id = ? AND (private = 0 OR side = ?)"


class Side(StrEnum):
    """Which party to the bill."""

    SELLER = "seller"
    BUYER = "buyer"


class Role(StrEnum):
    """Only an owner may set limits, approve or reject."""

    OWNER = "owner"
    AGENT = "agent"


class OfferStatus(StrEnum):
    """Worked out from the record, never stored."""

    OPEN = "open"
    AGREED = "agreed"
    REJECTED = "rejected"
    REPLACED = "replaced"
    EXPIRED = "expired"


class EventKind(StrEnum):
    """What a row in the record says happened."""

    LIMIT_SET = "limit_set"
    OFFERED = "offered"
    REFUSED = "refused"
    APPROVED = "approved"
    REJECTED = "rejected"


_PRIVATE_KINDS = frozenset({EventKind.LIMIT_SET, EventKind.REFUSED})


class OverLimitError(Exception):
    """An agent's offer is outside its owner's limit, or no limit is set."""


class OfferClosedError(Exception):
    """The offer is no longer open; `status` says why."""

    def __init__(self, status: OfferStatus) -> None:
        super().__init__(f"the offer is {status}")
        self.status = status


class StaleOfferError(Exception):
    """The bill read and the offer's bill are different versions."""


class AlreadyAgreedError(Exception):
    """The bill, unchanged, already has an agreed offer."""


@dataclass(frozen=True)
class Member:
    """One person or agent on one bill."""

    bill_id: str
    side: Side
    role: Role
    id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "side", Side(self.side))
        object.__setattr__(self, "role", Role(self.role))


@dataclass(frozen=True)
class Terms:
    """What comes off the bill, with the evidence or reason for each part."""

    paid_earlier: Money = _NO_MONEY
    bank_reference: str = ""
    taken_off: Money = _NO_MONEY
    reason: str = ""


@dataclass(frozen=True)
class Offer:
    """One offer as it stands at the time of reading."""

    id: int
    bill_id: str
    outstanding: Money  # the bill when the offer was made
    terms: Terms
    to_pay: Money
    made_by: Side
    expires_at: datetime
    status: OfferStatus
    approved_by: frozenset[Side]


@dataclass(frozen=True)
class Event:
    """One row of the record."""

    at: datetime
    kind: EventKind
    side: Side
    role: Role
    actor_id: str
    offer_id: int | None
    amount: Money | None  # the limit, or the offer's to_pay


class Agreements:
    """Limits, offers and approvals on bills, saved in the SQLite file at `path`."""

    def __init__(self, path: Path, *, erp: ErpAdapter, clock: Callable[[], datetime]) -> None:
        self._path = path
        self._erp = erp
        self._clock = clock
        with self._transaction() as db:
            for statement in _SCHEMA:
                db.execute(statement)

    def set_limit(self, member: Member, amount: Money) -> None:
        """Set the owner's side's limit; the newest one counts."""
        _require_owner(member, "set a limit")
        require_money(amount, "amount")
        now = read_clock(self._clock)
        with self._transaction() as db:
            _append(db, member, now, EventKind.LIMIT_SET, {"amount": amount.paise})

    def offer(self, member: Member, terms: Terms) -> Offer:
        """Make an offer, replacing any open one. A refusal is recorded before it is raised."""
        _validate_terms(terms)
        now = read_clock(self._clock)
        bill = self._read_bill(member.bill_id)
        if bill.docstatus != DocStatus.SUBMITTED:
            raise InvalidRequestError(f"bill {member.bill_id} is not submitted")
        deducted = terms.paid_earlier + terms.taken_off
        if deducted > bill.outstanding_amount:
            raise InvalidRequestError("deductions exceed the outstanding amount")
        to_pay = bill.outstanding_amount - deducted
        with self._transaction() as db:
            newest = _newest_offer(db, member.bill_id)
            if newest is not None:
                # `bill` was read before the lock: an older version must not replace an offer.
                offered_on = datetime.fromisoformat(json.loads(newest["body"])["modified"])
                older = bill.modified < offered_on
                if _to_offer(db, newest, now).status is OfferStatus.AGREED:
                    if older or _matches(newest, bill):
                        raise AlreadyAgreedError("this bill already has an agreed offer")
                elif older:
                    raise StaleOfferError("the bill read is older than the newest offer's")
            if member.role is Role.OWNER or _within_limit(db, member, to_pay):
                body: dict[str, int | str] = {
                    "amount": to_pay.paise,
                    "outstanding": bill.outstanding_amount.paise,
                    "modified": bill.modified.astimezone(UTC).isoformat(),
                    "paid_earlier": terms.paid_earlier.paise,
                    "bank_reference": terms.bank_reference,
                    "taken_off": terms.taken_off.paise,
                    "reason": terms.reason,
                }
                offer_id = _append(db, member, now, EventKind.OFFERED, body)
                return _to_offer(db, _offer_row(db, member.bill_id, offer_id), now)
            _append(db, member, now, EventKind.REFUSED, {"amount": to_pay.paise})
        # Raised after the commit, so the refusal stays on record.
        raise OverLimitError("the agent may not offer this amount")

    def approve(self, member: Member, offer_id: int) -> Offer:
        """Approve for the member's side; a second approval from that side saves nothing."""
        _require_owner(member, "approve")
        now = read_clock(self._clock)
        bill = self._read_bill(member.bill_id)
        with self._transaction() as db:
            row = _offer_row(db, member.bill_id, offer_id)
            offer = _to_offer(db, row, now)
            if member.side in offer.approved_by:
                return offer
            if offer.status is not OfferStatus.OPEN:
                raise OfferClosedError(offer.status)
            if not _matches(row, bill):
                raise StaleOfferError("the bill changed after this offer was made")
            body = {"amount": offer.to_pay.paise}
            _append(db, member, now, EventKind.APPROVED, body, offer_id)
            return _to_offer(db, row, now)

    def reject(self, member: Member, offer_id: int) -> Offer:
        """Reject an open offer for good."""
        _require_owner(member, "reject")
        now = read_clock(self._clock)
        with self._transaction() as db:
            row = _offer_row(db, member.bill_id, offer_id)
            offer = _to_offer(db, row, now)
            if offer.status is not OfferStatus.OPEN:
                raise OfferClosedError(offer.status)
            body = {"amount": offer.to_pay.paise}
            _append(db, member, now, EventKind.REJECTED, body, offer_id)
            return _to_offer(db, row, now)

    def current(self, member: Member) -> Offer | None:
        """The bill's newest offer, whatever its status."""
        return self._newest(member.bill_id)

    def agreed(self, bill_id: str) -> Offer | None:
        """The current offer if both owners approved it; for settlement only."""
        offer = self._newest(bill_id)
        return offer if offer is not None and offer.status is OfferStatus.AGREED else None

    def matches(self, offer_id: int, invoice: Invoice) -> bool:
        """Whether the bill is still as it was when that offer on it was made."""
        with self._transaction("BEGIN") as db:
            return _matches(_offer_row(db, invoice.id, offer_id), invoice)

    def history(self, member: Member) -> tuple[Event, ...]:
        """Shared events on the bill plus the member's side's private ones, oldest first."""
        with self._transaction("BEGIN") as db:
            rows = db.execute(
                f"SELECT * FROM events WHERE {_VISIBLE} ORDER BY seq",  # noqa: S608 - constant SQL
                (member.bill_id, member.side),
            ).fetchall()
        return tuple(
            Event(
                at=datetime.fromisoformat(row["at"]),
                kind=EventKind(row["kind"]),
                side=Side(row["side"]),
                role=Role(row["role"]),
                actor_id=row["actor_id"],
                # An OFFERED row's own seq is the offer id.
                offer_id=row["seq"] if row["kind"] == EventKind.OFFERED else row["offer_id"],
                amount=Money(json.loads(row["body"])["amount"]),
            )
            for row in rows
        )

    def visible_seq(self, member: Member) -> int:
        """The newest event seq this side may see, or 0."""
        with self._transaction("BEGIN") as db:
            row = db.execute(
                f"SELECT COALESCE(MAX(seq), 0) FROM events WHERE {_VISIBLE}",  # noqa: S608 - constant SQL
                (member.bill_id, member.side),
            ).fetchone()
        return int(row[0])

    def _newest(self, bill_id: str) -> Offer | None:
        now = read_clock(self._clock)
        with self._transaction("BEGIN") as db:
            row = _newest_offer(db, bill_id)
            return None if row is None else _to_offer(db, row, now)

    def _read_bill(self, bill_id: str) -> Invoice:
        # Called before any transaction, so a slow ERP never holds the database lock.
        # shortcut: ignores payments Razorpay captured but the ERP has not recorded,
        # add them when reconciliation exists (build step 5).
        return self._erp.get_invoice(bill_id)

    def _transaction(
        self, begin: str = "BEGIN IMMEDIATE"
    ) -> AbstractContextManager[sqlite3.Connection]:
        return transaction(self._path, begin)


def _require_owner(member: Member, action: str) -> None:
    if member.role is not Role.OWNER:
        raise PermissionDeniedError(f"only an owner may {action}")


def _validate_terms(terms: Terms) -> None:
    for name, amount, text_name, text, longest in (
        (
            "paid_earlier",
            terms.paid_earlier,
            "bank_reference",
            terms.bank_reference,
            _MAX_BANK_REFERENCE,
        ),
        ("taken_off", terms.taken_off, "reason", terms.reason, _MAX_REASON),
    ):
        require_money(amount, name)
        if not isinstance(text, str):
            raise InvalidRequestError(f"{text_name} must be a string")
        if len(text) > longest:
            raise InvalidRequestError(f"{text_name} must be at most {longest} characters")
        if amount.paise > 0:
            require_text(text, text_name)


def _append(
    db: sqlite3.Connection,
    member: Member,
    now: datetime,
    kind: EventKind,
    body: Mapping[str, int | str],
    offer_id: int | None = None,
) -> int:
    cursor = db.execute(
        "INSERT INTO events (bill_id, at, kind, side, role, actor_id, private, offer_id, body)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            member.bill_id,
            now.isoformat(),
            kind,
            member.side,
            member.role,
            member.id,
            kind in _PRIVATE_KINDS,
            offer_id,
            json.dumps(body),
        ),
    )
    return cast(int, cursor.lastrowid)  # always set after an INSERT


def _within_limit(db: sqlite3.Connection, member: Member, to_pay: Money) -> bool:
    row = db.execute(
        "SELECT body FROM events WHERE bill_id = ? AND side = ? AND kind = ?"
        " ORDER BY seq DESC LIMIT 1",
        (member.bill_id, member.side, EventKind.LIMIT_SET),
    ).fetchone()
    if row is None:
        return False
    limit = Money(json.loads(row["body"])["amount"])
    return to_pay >= limit if member.side is Side.SELLER else to_pay <= limit


def _offer_row(db: sqlite3.Connection, bill_id: str, offer_id: int) -> sqlite3.Row:
    # SQLite integers are 64-bit; binding a larger one raises OverflowError.
    if type(offer_id) is not int or not 1 <= offer_id <= 2**63 - 1:
        raise InvalidRequestError("offer_id must be an integer from 1 to 2**63 - 1")
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM events WHERE seq = ? AND bill_id = ? AND kind = ?",
        (offer_id, bill_id, EventKind.OFFERED),
    ).fetchone()
    if row is None:
        raise InvalidRequestError(f"no offer {offer_id} on bill {bill_id}")
    return row


def _newest_offer(db: sqlite3.Connection, bill_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM events WHERE bill_id = ? AND kind = ? ORDER BY seq DESC LIMIT 1",
        (bill_id, EventKind.OFFERED),
    ).fetchone()
    return row


def _matches(row: sqlite3.Row, bill: Invoice) -> bool:
    """Whether the bill is still as it was when the offer was made (always submitted then)."""
    body = json.loads(row["body"])
    return (
        bill.docstatus == DocStatus.SUBMITTED
        and bill.outstanding_amount == Money(body["outstanding"])
        and bill.modified.astimezone(UTC) == datetime.fromisoformat(body["modified"])
    )


def _status(
    db: sqlite3.Connection, row: sqlite3.Row, approved_by: frozenset[Side], now: datetime
) -> OfferStatus:
    rejected = db.execute(
        "SELECT 1 FROM events WHERE offer_id = ? AND kind = ?", (row["seq"], EventKind.REJECTED)
    ).fetchone()
    if rejected:
        return OfferStatus.REJECTED
    newest = _newest_offer(db, row["bill_id"])
    if newest is not None and newest["seq"] != row["seq"]:
        return OfferStatus.REPLACED
    if approved_by == frozenset(Side):
        return OfferStatus.AGREED
    if now >= datetime.fromisoformat(row["at"]) + OFFER_LIFETIME:
        return OfferStatus.EXPIRED
    return OfferStatus.OPEN


def _to_offer(db: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> Offer:
    body = json.loads(row["body"])
    approved_by = frozenset(
        Side(approval["side"])
        for approval in db.execute(
            "SELECT side FROM events WHERE offer_id = ? AND kind = ?",
            (row["seq"], EventKind.APPROVED),
        )
    )
    return Offer(
        id=row["seq"],
        bill_id=row["bill_id"],
        outstanding=Money(body["outstanding"]),
        terms=Terms(
            Money(body["paid_earlier"]),
            body["bank_reference"],
            Money(body["taken_off"]),
            body["reason"],
        ),
        to_pay=Money(body["amount"]),
        made_by=Side(row["side"]),
        expires_at=datetime.fromisoformat(row["at"]) + OFFER_LIFETIME,
        status=_status(db, row, approved_by, now),
        approved_by=approved_by,
    )
