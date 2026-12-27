"""The JSON the web layer sends, and whose turn a bill is."""

from collections.abc import Mapping, Sequence

from remit.agreement import Event, Member, Offer, OfferStatus, Role, Side
from remit.case import CaseState
from remit.money import Money
from remit.rooms import Message
from remit.settlement import SettlementView


def standing_json(
    member: Member, view: SettlementView, offer: Offer | None, private: Sequence[Message]
) -> dict[str, object]:
    """What the bill list and the snapshot both say; `private` is the member's side's channel."""
    return {
        "offer": offer_json(offer),
        "outstanding_paise": view.outstanding.paise,
        "left_paise": _left(view, offer).paise,
        "waiting_for": _waiting_for(member, view.state, offer, private),
    }


def settlement_json(view: SettlementView) -> dict[str, object]:
    """The settlement as the member's side may see it."""
    return {"state": view.state, "pay_url": view.pay_url, "paid_paise": view.paid.paise}


def offer_json(offer: Offer | None) -> dict[str, object] | None:
    """One offer, or None."""
    if offer is None:
        return None
    return {
        "id": offer.id,
        "outstanding_paise": offer.outstanding.paise,
        "paid_earlier_paise": offer.terms.paid_earlier.paise,
        "bank_reference": offer.terms.bank_reference,
        "taken_off_paise": offer.terms.taken_off.paise,
        "reason": offer.terms.reason,
        "to_pay_paise": offer.to_pay.paise,
        "made_by": offer.made_by,
        "expires_at": offer.expires_at.isoformat(),
        "status": offer.status,
        "approved_by": sorted(offer.approved_by),
    }


def message_json(message: Message, names: Mapping[str, str]) -> dict[str, str | None]:
    """One message; `author` is the person's name, or None for an agent."""
    return {
        "side": message.side,
        "role": message.role,
        "author_id": message.author_id,
        # By role, not id: an agent's id may match a person's.
        "author": None if message.role is Role.AGENT else names.get(message.author_id),
        "text": message.text,
        "at": message.at.isoformat(),
    }


def event_json(event: Event) -> dict[str, object]:
    """One row of the agreement record."""
    return {
        "at": event.at.isoformat(),
        "kind": event.kind,
        "side": event.side,
        "role": event.role,
        "actor_id": event.actor_id,
        "offer_id": event.offer_id,
        "amount_paise": None if event.amount is None else event.amount.paise,
    }


def _left(view: SettlementView, offer: Offer | None) -> Money:
    """What is still to be paid on the bill."""
    settled = view.state in (CaseState.PAID_PENDING_POSTING, CaseState.CLOSED)
    if settled or view.paid.paise:
        return Money(0)
    # Handed to people with nothing paid: none of the deal happened.
    if view.state is CaseState.ESCALATED:
        return view.outstanding
    # The saved deal is what is being paid, whatever offer came after it.
    if view.to_pay is not None:
        return view.to_pay
    if offer is not None and offer.status is OfferStatus.AGREED:
        return offer.to_pay
    return view.outstanding


def _waiting_for(
    member: Member, state: CaseState, offer: Offer | None, private: Sequence[Message]
) -> str:
    """Who the bill waits for: you, other, agents or nobody."""
    seller = member.side is Side.SELLER
    if state is CaseState.ESCALATED:
        return "you"
    if state is CaseState.CLOSED:
        return "nobody"
    if state is CaseState.LINK_ISSUED:
        return "other" if seller else "you"
    if state is CaseState.PAID_PENDING_POSTING:
        return "you" if seller else "other"
    if offer is not None and offer.status is OfferStatus.AGREED:
        return "nobody"
    if offer is not None and offer.status is OfferStatus.OPEN:
        return "other" if member.side in offer.approved_by else "you"
    # An agent's message last in my own private chat is a question for me.
    return "you" if private and private[-1].role is Role.AGENT else "agents"
