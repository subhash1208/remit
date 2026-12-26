from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol, TypedDict

from remit.errors import (
    FaultInjector,
    InvalidRequestError,
    KeyedLock,
    read_clock,
    require_aware,
    require_money,
    require_text,
)
from remit.money import Money


class LinkStatus(StrEnum):
    CREATED = "created"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class LinkPayment:
    payment_id: str
    amount: Money
    captured: bool
    amount_refunded: Money


@dataclass(frozen=True)
class PaymentLink:
    id: str
    invoice: str
    reference_id: str
    amount: Money
    expire_by: datetime
    status: LinkStatus
    short_url: str
    payments: tuple[LinkPayment, ...] = ()


class SentLinkRequest(TypedDict):
    reference_id: str
    amount: int
    customer: dict[str, str]
    expire_by: int
    accept_partial: bool
    reminder_enable: bool
    notify: dict[str, bool]


class PaymentLinkAdapter(Protocol):
    def create_link(
        self,
        *,
        invoice: str,
        seq: int,
        amount: Money,
        customer_name: str,
        expire_by: datetime,
    ) -> PaymentLink: ...

    def fetch_by_reference_id(self, reference_id: str) -> PaymentLink | None: ...

    def fetch(self, link_id: str) -> PaymentLink: ...

    def cancel(self, link_id: str) -> PaymentLink: ...


class SimulatedRazorpay(PaymentLinkAdapter):
    def __init__(self, *, clock: Callable[[], datetime]) -> None:
        self._clock = clock
        self._links: dict[str, PaymentLink] = {}
        # Lock order: invoice, then store. Never take an invoice lock while holding the store lock.
        self._invoice_locks = KeyedLock()
        # Plain Lock, not RLock: nothing re-enters it, so a nested take would deadlock.
        self._store_lock = threading.Lock()
        self._faults = FaultInjector("Razorpay", frozenset({"create_link", "cancel"}))
        self._link_sequence = 0
        self._payment_sequence = 0
        self.sent: list[SentLinkRequest] = []
        self.inject_fault = self._faults.arm

    @property
    def link_count(self) -> int:
        """Number of links held; a test seam for asserting that no link was created."""
        return len(self._links)

    def create_link(
        self,
        *,
        invoice: str,
        seq: int,
        amount: Money,
        customer_name: str,
        expire_by: datetime,
    ) -> PaymentLink:
        """Create a link. A reference_id already in use is rejected, as Razorpay does.

        After a timeout, call fetch_by_reference_id to learn whether the link exists;
        do not retry create_link.
        """
        return self._faults.run(
            "create_link",
            lambda: self._create_once(invoice, seq, amount, customer_name, expire_by),
        )

    def fetch_by_reference_id(self, reference_id: str) -> PaymentLink | None:
        require_text(reference_id, "reference_id")
        return self._find(reference_id)

    def fetch(self, link_id: str) -> PaymentLink:
        return self._get(link_id)

    def cancel(self, link_id: str) -> PaymentLink:
        return self._faults.run("cancel", lambda: self._cancel_once(link_id))

    def simulate_customer_payment(self, link_id: str, amount: Money) -> LinkPayment:
        require_money(amount, "amount")
        with self._invoice_locks.hold(self._lookup(link_id).invoice):
            link = self._get(link_id)
            if link.status is not LinkStatus.CREATED:
                raise InvalidRequestError(f"cannot pay a link in status {link.status}")
            if amount != link.amount:
                raise InvalidRequestError(
                    "accept_partial is false: payment must equal the link amount"
                )
            with self._store_lock:
                self._payment_sequence += 1
                payment = LinkPayment(
                    payment_id=f"pay_sim_{self._payment_sequence:04d}",
                    amount=amount,
                    captured=True,
                    amount_refunded=Money(0),
                )
                self._links[link_id] = replace(
                    link, status=LinkStatus.PAID, payments=(*link.payments, payment)
                )
            return payment

    def _create_once(
        self, invoice: str, seq: int, amount: Money, customer_name: str, expire_by: datetime
    ) -> PaymentLink:
        reference_id, expire_by = self._validate_request(
            invoice, seq, amount, customer_name, expire_by
        )
        with self._invoice_locks.hold(invoice):
            with self._store_lock:
                self.sent.append(
                    {
                        "reference_id": reference_id,
                        "amount": amount.paise,
                        "customer": {"name": customer_name},
                        "expire_by": int(expire_by.timestamp()),
                        "accept_partial": False,
                        "reminder_enable": False,
                        "notify": {"sms": False, "email": False},
                    }
                )
            if self._find(reference_id) is not None:
                raise InvalidRequestError(f"reference_id {reference_id} already exists")
            with self._store_lock:
                self._link_sequence += 1
                link_id = f"plink_sim_{self._link_sequence:04d}"
                link = PaymentLink(
                    id=link_id,
                    invoice=invoice,
                    reference_id=reference_id,
                    amount=amount,
                    expire_by=expire_by,
                    status=LinkStatus.CREATED,
                    short_url=f"/demo/pay/{link_id}",
                )
                self._links[link.id] = link
            return link

    def _validate_request(
        self, invoice: str, seq: int, amount: Money, customer_name: str, expire_by: datetime
    ) -> tuple[str, datetime]:
        if type(seq) is not int or seq < 1:
            raise InvalidRequestError("seq must be an integer of at least 1")
        require_text(invoice, "invoice")
        require_text(customer_name, "customer_name")
        require_money(amount, "amount")
        reference_id = f"{invoice}-{seq}"
        if len(reference_id) > 40:
            raise InvalidRequestError("reference_id is longer than 40 characters")
        if amount.paise == 0:
            raise InvalidRequestError("a payment link needs a positive amount")
        if not isinstance(expire_by, datetime):
            raise InvalidRequestError("expire_by must be a datetime")
        require_aware(expire_by, "expire_by")
        expire_by = expire_by.replace(microsecond=0)
        if expire_by - self._now() < timedelta(minutes=20):
            raise InvalidRequestError("expire_by must be at least 20 minutes ahead")
        return reference_id, expire_by

    def _cancel_once(self, link_id: str) -> PaymentLink:
        with self._invoice_locks.hold(self._lookup(link_id).invoice):
            link = self._get(link_id)
            if link.status is LinkStatus.CANCELLED:
                return link
            if link.status is not LinkStatus.CREATED:
                raise InvalidRequestError(f"cannot cancel a link in status {link.status}")
            cancelled = replace(link, status=LinkStatus.CANCELLED)
            with self._store_lock:
                self._links[link_id] = cancelled
            return cancelled

    def _now(self) -> datetime:
        return read_clock(self._clock)

    def _expire_if_due(self, link: PaymentLink) -> PaymentLink:
        # Lock-free check first: only a due, open link needs the invoice lock.
        if not self._is_due(link):
            return link
        # The lock-free read may see a pre-payment snapshot, a valid point before that write;
        # the locked re-check below is what decides.
        # The invoice lock, not a link lock: an expiry must not interleave with a payment or cancel.
        with self._invoice_locks.hold(link.invoice):
            current = self._links[link.id]
            if self._is_due(current):
                current = replace(current, status=LinkStatus.EXPIRED)
                with self._store_lock:
                    self._links[current.id] = current
            return current

    def _is_due(self, link: PaymentLink) -> bool:
        is_open = link.status in (LinkStatus.CREATED, LinkStatus.PARTIALLY_PAID)
        return is_open and self._now() >= link.expire_by

    def _find(self, reference_id: str) -> PaymentLink | None:
        with self._store_lock:
            link = next((x for x in self._links.values() if x.reference_id == reference_id), None)
        # Release first: _expire_if_due takes an invoice lock, which cannot nest in the store lock.
        return None if link is None else self._expire_if_due(link)

    def _lookup(self, link_id: str) -> PaymentLink:
        require_text(link_id, "link_id")
        # Lock-free read: dict.get is atomic and PaymentLink is frozen, so no torn read.
        link = self._links.get(link_id)
        if link is None:
            raise InvalidRequestError(f"unknown payment link {link_id}")
        return link

    def _get(self, link_id: str) -> PaymentLink:
        return self._expire_if_due(self._lookup(link_id))
