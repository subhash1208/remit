"""The one move an agent may propose, and the server code that checks and carries it out."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol

from remit.agreement import (
    Agreements,
    AlreadyAgreedError,
    Member,
    Offer,
    OfferStatus,
    OverLimitError,
    Role,
    Side,
    StaleOfferError,
    Terms,
)
from remit.erp import ErpAdapter
from remit.errors import InvalidRequestError, KeyedLock, read_clock
from remit.money import Money
from remit.people import BillSides, Language, People
from remit.records import CompanyRecords
from remit.rooms import Channel, Message, Rooms, clean_text

_OWNER_QUIET = timedelta(seconds=60)
_MAX_AGENT_RUN = 6
_MAX_REFUSALS = 3
_NO_MONEY = Money(0)
_NO_RECORDS = CompanyRecords(bank=(), items=(), notes=())
# Offers in these states still lay claim to their bank line.
_CLAIMING = frozenset({OfferStatus.OPEN, OfferStatus.AGREED})
# The Hindi and Telugu wording is a draft until a native speaker checks it.
_ASK_OWNER = {
    Language.EN: "I need your help to go on. Please check and tell me what to do.",
    Language.HI: "आगे बढ़ने के लिए मुझे आपकी मदद चाहिए। कृपया देखकर बताएँ कि क्या करना है।",
    Language.TE: "ముందుకు వెళ్లడానికి నాకు మీ సహాయం కావాలి. దయచేసి చూసి, ఏం చేయాలో చెప్పండి.",
}

_log = logging.getLogger(__name__)


class MoveKind(StrEnum):
    """Everything an agent can ask for; approving is not among them."""

    SAY = "say"
    OFFER = "offer"
    ASK_PEOPLE = "ask_people"
    WAIT = "wait"


@dataclass(frozen=True)
class Move:
    """What a brain proposes for one turn."""

    kind: MoveKind
    text: str = ""
    terms: Terms | None = None


@dataclass(frozen=True)
class RoomView:
    """Everything a room turn may know: no limit and no private message."""

    side: Side
    my_company: str
    other_company: str
    language: Language
    outstanding: Money
    records: CompanyRecords
    messages: tuple[Message, ...]
    offer: Offer | None
    last_refusal: str | None


class Brain(Protocol):
    """Whatever chooses an agent's moves."""

    def room_move(self, view: RoomView) -> Move: ...


class ScriptedBrain:
    """Plays a list of moves, one per turn, then waits."""

    def __init__(self, moves: Sequence[Move]) -> None:
        self._moves = iter(moves)

    def room_move(self, view: RoomView) -> Move:
        """The next move of the script."""
        return next(self._moves, Move(MoveKind.WAIT))


class AgentRunner:
    """Gives the agents their turns and holds each move to the rules."""

    def __init__(
        self,
        *,
        agreements: Agreements,
        rooms: Rooms,
        people: People,
        records: Mapping[str, CompanyRecords],  # by company
        erp: ErpAdapter,
        brains: Mapping[Side, Brain],
        clock: Callable[[], datetime],
    ) -> None:
        self._agreements = agreements
        self._rooms = rooms
        self._people = people
        self._records = records
        self._erp = erp
        self._brains = brains
        self._clock = clock
        # shortcut: both locks cover one runner in one process, guard in the database before
        # running more. Lock order: bill, then seller.
        self._bill_locks = KeyedLock()
        self._bank_locks = KeyedLock()
        # shortcut: (refusals in a row, last reason) is lost on restart, save it if a real
        # model makes the extra tries costly.
        self._refusals: dict[tuple[str, Side], tuple[int, str]] = {}

    def step(self, bill_id: str) -> bool:
        """Let at most one agent on the bill take a turn; True if one did something."""
        with self._bill_locks.hold(bill_id):
            sides = self._people.bill(bill_id)
            offer = self._agreements.current(_agent(bill_id, Side.SELLER))
            if offer is not None and offer.status is OfferStatus.AGREED:
                return False
            room = self._rooms.messages(_agent(bill_id, Side.SELLER), Channel.ROOM)
            last = room[-_MAX_AGENT_RUN:]
            if len(last) == _MAX_AGENT_RUN and all(m.role is Role.AGENT for m in last):
                return False
            # The seller's agent opens an empty room.
            for side in Side if room else (Side.SELLER,):
                member = _agent(bill_id, side)
                if not self._may_move(member, room):
                    continue
                move = self._propose(member, sides, offer, room)
                if move.kind is MoveKind.WAIT:
                    continue
                if move.kind is MoveKind.SAY and not move.text.strip():
                    continue
                return self._carry_out(member, sides, move)
            return False

    def _may_move(self, member: Member, room: Sequence[Message]) -> bool:
        if room and (room[-1].side, room[-1].role) == (member.side, Role.AGENT):
            return False
        now = read_clock(self._clock)
        if any(
            (m.side, m.role) == (member.side, Role.OWNER) and now - m.at < _OWNER_QUIET
            for m in room
        ):
            return False
        # An agent's private message is a question; it waits for its owner's answer.
        private = self._rooms.messages(member, Channel.PRIVATE)
        return not private or private[-1].role is not Role.AGENT

    def _propose(
        self, member: Member, sides: BillSides, offer: Offer | None, room: tuple[Message, ...]
    ) -> Move:
        refusals, last_refusal = self._refusals.get((member.bill_id, member.side), (0, None))
        if refusals >= _MAX_REFUSALS:
            return Move(MoveKind.ASK_PEOPLE)
        mine, theirs = _companies(sides, member.side)
        return self._brains[member.side].room_move(
            RoomView(
                side=member.side,
                my_company=mine,
                other_company=theirs,
                language=self._people.owner_language(mine),
                outstanding=self._erp.get_invoice(member.bill_id).outstanding_amount,
                records=self._records.get(mine, _NO_RECORDS),
                messages=room,
                offer=offer,
                last_refusal=last_refusal,
            )
        )

    def _carry_out(self, member: Member, sides: BillSides, move: Move) -> bool:
        """False only if the offer lost to an agreement or a change of the bill."""
        key = (member.bill_id, member.side)
        refusal = None
        try:
            match move.kind:
                case MoveKind.SAY:
                    self._rooms.post(member, Channel.ROOM, move.text)
                    return True  # talk does not reset the count of refusals
                case MoveKind.ASK_PEOPLE:
                    text = move.text
                    if not text.strip():
                        mine, _ = _companies(sides, member.side)
                        text = _ASK_OWNER[self._people.owner_language(mine)]
                    self._rooms.post(member, Channel.PRIVATE, text)
                case MoveKind.OFFER:
                    refusal = self._offer(member, sides.seller, move)
        except (AlreadyAgreedError, StaleOfferError):
            return False
        except OverLimitError:
            refusal = "over_limit"
        except InvalidRequestError:
            refusal = "invalid_move"
        if refusal is None:
            self._refusals.pop(key, None)
        else:
            _log.info("bill %s: %s agent refused: %s", member.bill_id, member.side, refusal)
            self._refusals[key] = (self._refusals.get(key, (0, ""))[0] + 1, refusal)
        return True

    def _offer(self, member: Member, seller: str, move: Move) -> str | None:
        """Make the offer and post its words; return why not if the bank line does not cover it."""
        terms = move.terms
        if terms is None:
            raise InvalidRequestError("an offer needs terms")
        # Checked first: an offer must not be saved if its words cannot be posted.
        text = clean_text(move.text) if move.text.strip() else ""
        # Held over check and offer, so two bills cannot both claim the same money.
        with self._bank_locks.hold(seller):
            if terms.paid_earlier != _NO_MONEY and not self._line_covers(
                member.bill_id, seller, terms.bank_reference, terms.paid_earlier
            ):
                return "payment_not_found"
            self._agreements.offer(member, terms)
        if text:
            self._rooms.post(member, Channel.ROOM, text)
        return None

    def _line_covers(self, bill_id: str, seller: str, reference: str, amount: Money) -> bool:
        records = self._records.get(seller, _NO_RECORDS)
        line = next((x for x in records.bank if x.reference == reference), None)
        if line is None:
            return False
        for other in self._people.bills_of(seller):
            if other.bill_id == bill_id or other.seller != seller:
                continue
            offer = self._agreements.current(_agent(other.bill_id, Side.SELLER))
            if (
                offer is not None
                and offer.status in _CLAIMING
                and offer.terms.bank_reference == reference
            ):
                amount += offer.terms.paid_earlier
        return amount <= line.amount


def _agent(bill_id: str, side: Side) -> Member:
    return Member(bill_id, side, Role.AGENT, f"{side}-agent")


def _companies(sides: BillSides, side: Side) -> tuple[str, str]:
    """The side's own company, then the other."""
    pair = (sides.seller, sides.buyer)
    return pair if side is Side.SELLER else pair[::-1]
