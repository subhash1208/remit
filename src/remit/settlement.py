"""From an agreed offer to payment and closing."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from remit.agreement import Agreements, Member, Role, Side
from remit.case import Case, CaseState, Postcondition
from remit.erp import DocStatus, ErpAdapter, Principal
from remit.errors import (
    InvalidRequestError,
    KeyedLock,
    PermissionDeniedError,
    UpstreamError,
    read_clock,
)
from remit.money import Money
from remit.razorpay import LinkStatus, PaymentLink, PaymentLinkAdapter
from remit.settlement_steps import Deal, Kind, Step, StepLog, deal_of, replay, saved_deal

_LINK_LIFETIME = timedelta(days=7)
_log = logging.getLogger(__name__)


class NotReadyError(InvalidRequestError):
    """The bill is not in a state that can be closed."""


@dataclass(frozen=True)
class SettlementView:
    """What one side sees of a bill's settlement."""

    state: CaseState
    pay_url: str | None  # buyer's side only, while a link is open
    paid: Money  # through the payment link
    outstanding: Money  # in the seller's books
    to_pay: Money | None  # from the saved deal; None until settlement has saved a step


class Settlement:
    """Takes agreed bills to payment and closing; steps are saved in the SQLite file at `path`."""

    def __init__(
        self,
        path: Path,
        *,
        agreements: Agreements,
        seller_erp: ErpAdapter,
        buyer_erp: ErpAdapter,
        razorpay: PaymentLinkAdapter,
        clock: Callable[[], datetime],
    ) -> None:
        self._agreements = agreements
        self._seller_erp = seller_erp
        self._buyer_erp = buyer_erp
        self._razorpay = razorpay
        self._clock = clock
        # shortcut: the per-bill lock covers one process, guard in the database before running more
        self._locks = KeyedLock()
        self._log_of_steps = StepLog(path, clock=clock)

    def advance(self, bill_id: str, customer_name: str) -> None:
        """Take the next step if one is due; safe to repeat. Upstream errors are raised."""
        with self._locks.hold(bill_id):
            steps = self._log_of_steps.read(bill_id)
            if replay(steps).state not in (CaseState.OPEN, CaseState.LINK_ISSUED):
                return
            if steps:
                deal = saved_deal(steps)
            else:
                offer = self._agreements.agreed(bill_id)
                if offer is None:
                    return
                deal = deal_of(offer)
            seq = next((int(s.body["seq"]) for s in reversed(steps) if "seq" in s.body), 1)
            if steps and steps[-1].kind is Kind.LINK_READY:
                self._follow_link(bill_id, deal, steps, seq, customer_name)
            else:
                self._open_link(bill_id, deal, steps, seq, customer_name)

    def record_and_close(self, member: Member) -> SettlementView:
        """Record the amounts in both companies' books and close; the seller's owner only."""
        if (member.side, member.role) != (Side.SELLER, Role.OWNER):
            raise PermissionDeniedError("only the seller's owner may record and close")
        with self._locks.hold(member.bill_id):
            steps = self._log_of_steps.read(member.bill_id)
            case = replay(steps)
            if case.state is CaseState.PAID_PENDING_POSTING:
                self._close(member.bill_id, steps, case)
            elif case.state is not CaseState.CLOSED:
                raise NotReadyError(f"bill {member.bill_id} is not ready to close")
        return self.view(member)

    def view(self, member: Member) -> SettlementView:
        """The bill's settlement as the member's side may see it."""
        steps = self._log_of_steps.read(member.bill_id)
        state = replay(steps).state
        url = None
        if state is CaseState.LINK_ISSUED and member.side is Side.BUYER:
            # No url while a replacement link is only requested: the older link has expired.
            url = steps[-1].body.get("url")
        to_pay = Money(saved_deal(steps)["to_pay"]) if steps else None
        paid = any(step.kind is Kind.PAID for step in steps)
        return SettlementView(
            state=state,
            pay_url=None if url is None else str(url),
            paid=to_pay if paid and to_pay is not None else Money(0),
            outstanding=self._seller_erp.get_invoice(member.bill_id).outstanding_amount,
            to_pay=to_pay,
        )

    def visible_seq(self, bill_id: str) -> int:
        """The bill's newest saved step, or 0."""
        return self._log_of_steps.newest_seq(bill_id)

    def _open_link(
        self, bill_id: str, deal: Deal, steps: Sequence[Step], seq: int, customer_name: str
    ) -> None:
        # An earlier call may have created the link and lost the reply, so look before creating.
        link = self._razorpay.fetch_by_reference_id(f"{bill_id}-{seq}")
        if link is not None and link.amount != Money(deal["to_pay"]):
            self._escalate(bill_id, deal, steps, "link_mismatch")
            return
        # Checked before a link is made and before a found one is shown.
        problem = self._books_problem(bill_id, deal)
        if problem is not None:
            self._escalate(bill_id, deal, steps, problem)
            return
        if deal["to_pay"] == 0:
            self._log_of_steps.save(bill_id, deal, steps, Kind.NOTHING_TO_PAY)
            return
        if not steps or steps[-1].kind is not Kind.LINK_REQUESTED:
            self._log_of_steps.save(bill_id, deal, steps, Kind.LINK_REQUESTED, seq=seq)
        if link is None:
            link = self._razorpay.create_link(
                invoice=bill_id,
                seq=seq,
                amount=Money(deal["to_pay"]),
                customer_name=customer_name,
                expire_by=read_clock(self._clock) + _LINK_LIFETIME,
            )
        self._log_of_steps.save(bill_id, deal, steps, Kind.LINK_READY, seq=seq, url=link.short_url)

    def _follow_link(
        self, bill_id: str, deal: Deal, steps: Sequence[Step], seq: int, customer_name: str
    ) -> None:
        link = self._razorpay.fetch_by_reference_id(f"{bill_id}-{seq}")
        if link is None:
            self._escalate(bill_id, deal, steps, "link_missing")
        elif link.amount != Money(deal["to_pay"]):
            self._escalate(bill_id, deal, steps, "link_mismatch")
        elif link.status is LinkStatus.EXPIRED:
            # Money already taken on a dead link must not be asked for again.
            if link.payments:
                self._escalate(bill_id, deal, steps, "unexpected_payment")
            else:
                self._open_link(bill_id, deal, steps, seq + 1, customer_name)
        elif link.status is LinkStatus.PAID:
            payment_id = _accepted_payment(link, Money(deal["to_pay"]))
            if payment_id is None:
                self._escalate(bill_id, deal, steps, "unexpected_payment")
            else:
                self._log_of_steps.save(bill_id, deal, steps, Kind.PAID, payment_id=payment_id)
        elif link.status is not LinkStatus.CREATED:
            self._escalate(bill_id, deal, steps, f"link_{link.status}")

    def _books_problem(self, bill_id: str, deal: Deal) -> str | None:
        seller = self._seller_erp.get_invoice(bill_id)
        buyer = self._buyer_erp.get_invoice(bill_id)
        if not self._agreements.matches(deal["offer_id"], seller):
            return "bill_changed"
        if (buyer.docstatus, buyer.outstanding_amount) != (
            DocStatus.SUBMITTED,
            Money(deal["outstanding"]),
        ):
            return "books_differ"
        return None

    def _close(self, bill_id: str, steps: Sequence[Step], case: Case) -> None:
        deal = saved_deal(steps)
        payment_id = next((str(s.body["payment_id"]) for s in steps if s.kind is Kind.PAID), "")
        erps = (self._seller_erp, self._buyer_erp)
        try:
            for erp in erps:
                # Fixed references: a repeat returns the stored entry instead of posting again.
                for record, paise, reference_no in (
                    (
                        erp.record_payment,
                        deal["paid_earlier"],
                        f"{deal['bank_reference']}#{bill_id}",
                    ),
                    (
                        erp.record_credit,
                        deal["taken_off"],
                        f"CREDIT-{bill_id}-{deal['offer_id']}",
                    ),
                    (erp.record_payment, deal["to_pay"], payment_id),
                ):
                    if paise:
                        record(
                            Principal.AGENT_POSTER,
                            invoice_id=bill_id,
                            amount=Money(paise),
                            reference_no=reference_no,
                        )
        except InvalidRequestError:
            self._escalate(bill_id, deal, steps, "books_differ")
            return
        if any(erp.get_invoice(bill_id).outstanding_amount != Money(0) for erp in erps):
            raise UpstreamError(f"bill {bill_id} still shows an amount due", retryable=True)
        case.transition(CaseState.CLOSED, postcondition=Postcondition.VERIFIED)
        self._log_of_steps.save(bill_id, deal, steps, Kind.CLOSED)

    def _escalate(self, bill_id: str, deal: Deal, steps: Sequence[Step], reason: str) -> None:
        _log.warning("bill %s escalated: %s", bill_id, reason)
        self._log_of_steps.save(bill_id, deal, steps, Kind.ESCALATED, code=reason)


def _accepted_payment(link: PaymentLink, to_pay: Money) -> str | None:
    """The payment's id, only for one captured, unrefunded payment of exactly `to_pay`."""
    if len(link.payments) != 1:
        return None
    (payment,) = link.payments
    good = payment.captured and payment.amount_refunded == Money(0) and payment.amount == to_pay
    return payment.payment_id if good else None
