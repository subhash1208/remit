"""A bill's settlement as append-only saved steps, replayed through the case state machine."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple, TypedDict, cast

from remit.agreement import Offer
from remit.case import Case, CaseState, Postcondition
from remit.errors import read_clock
from remit.store import append_only, transaction

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS settlement_steps (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        bill_id TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL
    ) STRICT""",
    "CREATE INDEX IF NOT EXISTS settlement_steps_bill ON settlement_steps (bill_id)",
    *append_only("settlement_steps"),
)


class Kind(StrEnum):
    """What a saved step says happened."""

    LINK_REQUESTED = "link_requested"
    LINK_READY = "link_ready"
    NOTHING_TO_PAY = "nothing_to_pay"
    PAID = "paid"
    ESCALATED = "escalated"
    CLOSED = "closed"


# LINK_REQUESTED changes no state.
_STATE_AFTER = {
    Kind.LINK_READY: CaseState.LINK_ISSUED,
    Kind.NOTHING_TO_PAY: CaseState.PAID_PENDING_POSTING,
    Kind.PAID: CaseState.PAID_PENDING_POSTING,
    Kind.ESCALATED: CaseState.ESCALATED,
    Kind.CLOSED: CaseState.CLOSED,
}


class Step(NamedTuple):
    """One saved step."""

    kind: Kind
    body: dict[str, str | int]


class Deal(TypedDict):
    """The agreed amounts in paise, saved with a bill's first step and used from then on."""

    offer_id: int
    outstanding: int
    paid_earlier: int
    bank_reference: str
    taken_off: int
    reason: str
    to_pay: int


def deal_of(offer: Offer) -> Deal:
    """The parts of an agreed offer that settlement keeps."""
    return Deal(
        offer_id=offer.id,
        outstanding=offer.outstanding.paise,
        paid_earlier=offer.terms.paid_earlier.paise,
        bank_reference=offer.terms.bank_reference,
        taken_off=offer.terms.taken_off.paise,
        reason=offer.terms.reason,
        to_pay=offer.to_pay.paise,
    )


def saved_deal(steps: Sequence[Step]) -> Deal:
    """The deal held by the first step."""
    return cast(Deal, steps[0].body)


def replay(steps: Sequence[Step]) -> Case:
    """The case as the saved steps leave it."""
    case = Case()
    for step in steps:
        state = _STATE_AFTER.get(step.kind)
        # A replacement link is announced while the case is already LINK_ISSUED.
        repeated = step.kind is Kind.LINK_READY and case.state is state
        if state is None or repeated:
            continue
        verified = Postcondition.VERIFIED if step.kind is Kind.CLOSED else None
        case.transition(state, postcondition=verified)
    return case


class StepLog:
    """The saved steps of every bill, in the SQLite file at `path`."""

    def __init__(self, path: Path, *, clock: Callable[[], datetime]) -> None:
        self._path = path
        self._clock = clock
        with transaction(path) as db:
            for statement in _SCHEMA:
                db.execute(statement)

    def read(self, bill_id: str) -> list[Step]:
        """The bill's steps, oldest first."""
        with transaction(self._path, "BEGIN") as db:
            rows = db.execute(
                "SELECT kind, body FROM settlement_steps WHERE bill_id = ? ORDER BY seq",
                (bill_id,),
            ).fetchall()
        return [Step(Kind(row["kind"]), json.loads(row["body"])) for row in rows]

    def save(
        self,
        bill_id: str,
        deal: Deal,
        steps: Sequence[Step],
        kind: Kind,
        **extra: str | int,
    ) -> None:
        """Append a step; with no earlier `steps` it carries the deal."""
        body = extra if steps else {**deal, **extra}
        with transaction(self._path) as db:
            db.execute(
                "INSERT INTO settlement_steps (bill_id, at, kind, body) VALUES (?, ?, ?, ?)",
                (bill_id, read_clock(self._clock).isoformat(), kind, json.dumps(body)),
            )

    def newest_seq(self, bill_id: str) -> int:
        """The bill's newest saved step, or 0."""
        with transaction(self._path, "BEGIN") as db:
            row = db.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM settlement_steps WHERE bill_id = ?", (bill_id,)
            ).fetchone()
        return int(row[0])
