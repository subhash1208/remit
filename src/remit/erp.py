from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import IntEnum, StrEnum
from typing import Protocol

from remit.errors import (
    FaultInjector,
    InvalidRequestError,
    KeyedLock,
    PermissionDeniedError,
    read_clock,
    require_aware,
    require_money,
    require_text,
)
from remit.money import Money


class DocStatus(IntEnum):
    DRAFT = 0
    SUBMITTED = 1
    CANCELLED = 2


class Principal(StrEnum):
    AGENT_READER = "agent_reader"
    AGENT_POSTER = "agent_poster"


@dataclass(frozen=True)
class Contact:
    name: str
    email: str


@dataclass(frozen=True)
class Invoice:
    # Mirrors ERPNext's stored outstanding_amount. StandInErp keeps it equal to total minus
    # live entries (no total is stored); tests/test_properties_erp.py checks that invariant.
    id: str
    outstanding_amount: Money
    modified: datetime
    docstatus: DocStatus
    contact: Contact

    def __post_init__(self) -> None:
        require_text(self.id, "invoice.id")
        require_aware(self.modified, "modified")
        has_docstatus_type = type(self.docstatus) is int or isinstance(self.docstatus, DocStatus)
        if not has_docstatus_type or self.docstatus not in DocStatus:
            raise ValueError(f"invalid docstatus for invoice {self.id}")
        object.__setattr__(self, "docstatus", DocStatus(self.docstatus))


class EntryKind(StrEnum):
    """Money received, or an amount taken off the bill."""

    PAYMENT = "payment"
    CREDIT = "credit"


@dataclass(frozen=True)
class PaymentEntry:
    name: str
    invoice_id: str
    amount: Money
    reference_no: str
    docstatus: DocStatus
    kind: EntryKind = EntryKind.PAYMENT


class ErpAdapter(Protocol):
    def get_invoice(self, invoice_id: str) -> Invoice: ...

    def get_primary_contact(self, invoice_id: str) -> Contact: ...

    def list_payment_entries(self, reference_no: str) -> list[PaymentEntry]: ...

    def record_payment(
        self,
        principal: Principal,
        *,
        invoice_id: str,
        amount: Money,
        reference_no: str,
    ) -> PaymentEntry: ...

    def record_credit(
        self,
        principal: Principal,
        *,
        invoice_id: str,
        amount: Money,
        reference_no: str,
    ) -> PaymentEntry: ...

    def cancel_payment_entry(self, principal: Principal, name: str) -> PaymentEntry: ...


class StandInErp(ErpAdapter):
    def __init__(self, *, clock: Callable[[], datetime], invoices: Iterable[Invoice]) -> None:
        self._clock = clock
        self._invoices: dict[str, Invoice] = {}
        # Setup faults raise TypeError or ValueError. A blank, None or non-string invoice id never
        # gets here: building the Invoice raises InvalidRequestError in Invoice.__post_init__.
        for invoice in invoices:
            if not isinstance(invoice, Invoice):
                raise TypeError("invoices must contain Invoice instances")
            if not isinstance(invoice.outstanding_amount, Money):
                raise TypeError("outstanding_amount must be Money")
            if invoice.id in self._invoices:
                raise ValueError(f"duplicate invoice id {invoice.id}")
            self._invoices[invoice.id] = invoice
        self._entries: dict[str, PaymentEntry] = {}
        self._entry_sequence = 0
        self._locks = KeyedLock()
        self._store_lock = threading.RLock()
        self._faults = FaultInjector(
            "ERP", frozenset({"record_payment", "record_credit", "cancel_payment_entry"})
        )
        self.inject_fault = self._faults.arm

    def get_invoice(self, invoice_id: str) -> Invoice:
        return self._require_invoice(invoice_id)

    def get_primary_contact(self, invoice_id: str) -> Contact:
        return self._require_invoice(invoice_id).contact

    def invoice_snapshot(self, invoice_id: str) -> tuple[Invoice, tuple[PaymentEntry, ...]]:
        """The invoice and its live entries, read in one critical section."""
        with self._store_lock:
            invoice = self._require_invoice(invoice_id)
            live = tuple(
                entry
                for entry in self._entries.values()
                if entry.invoice_id == invoice_id and _is_live(entry)
            )
        return invoice, live

    def list_payment_entries(self, reference_no: str) -> list[PaymentEntry]:
        require_text(reference_no, "reference_no")
        with self._store_lock:
            entries = list(self._entries.values())
        return [
            entry for entry in entries if entry.reference_no == reference_no and _is_live(entry)
        ]

    def record_payment(
        self,
        principal: Principal,
        *,
        invoice_id: str,
        amount: Money,
        reference_no: str,
    ) -> PaymentEntry:
        return self._faults.run(
            "record_payment",
            lambda: self._record_once(
                EntryKind.PAYMENT, principal, invoice_id, amount, reference_no
            ),
        )

    def record_credit(
        self,
        principal: Principal,
        *,
        invoice_id: str,
        amount: Money,
        reference_no: str,
    ) -> PaymentEntry:
        return self._faults.run(
            "record_credit",
            lambda: self._record_once(
                EntryKind.CREDIT, principal, invoice_id, amount, reference_no
            ),
        )

    def _record_once(
        self,
        kind: EntryKind,
        principal: Principal,
        invoice_id: str,
        amount: Money,
        reference_no: str,
    ) -> PaymentEntry:
        _require_poster(principal, "record")
        require_text(invoice_id, "invoice_id")
        require_money(amount, "amount")
        # The duplicate check spans invoices, so it must share one critical section with the insert.
        with self._locks.hold(invoice_id), self._store_lock:
            live = next(iter(self.list_payment_entries(reference_no)), None)
            if live is not None:
                if (live.invoice_id, live.amount, live.kind) != (invoice_id, amount, kind):
                    raise InvalidRequestError(
                        f"reference_no {reference_no} is recorded for other terms"
                    )
                return live
            invoice = self._require_invoice(invoice_id)
            if invoice.docstatus != DocStatus.SUBMITTED:
                raise InvalidRequestError(f"invoice {invoice_id} is not submitted")
            if amount.paise == 0 or amount > invoice.outstanding_amount:
                raise InvalidRequestError("payment must be positive and not exceed outstanding")
            return self._post(invoice, amount, reference_no, kind)

    def cancel_payment_entry(self, principal: Principal, name: str) -> PaymentEntry:
        return self._faults.run("cancel_payment_entry", lambda: self._cancel_once(principal, name))

    def _cancel_once(self, principal: Principal, name: str) -> PaymentEntry:
        _require_poster(principal, "cancel")
        require_text(name, "name")
        with self._store_lock:
            entry = self._entries.get(name)
        if entry is None:
            raise InvalidRequestError(f"payment entry {name} is not live")
        with self._locks.hold(entry.invoice_id), self._store_lock:
            entry = self._entries[name]
            if not _is_live(entry):
                raise InvalidRequestError(f"payment entry {name} is not live")
            invoice = self._require_invoice(entry.invoice_id)
            self._set_outstanding(invoice, invoice.outstanding_amount + entry.amount)
            cancelled = replace(entry, docstatus=DocStatus.CANCELLED)
            self._entries[name] = cancelled
            return cancelled

    # Caller holds the store lock.
    def _post(
        self, invoice: Invoice, amount: Money, reference_no: str, kind: EntryKind
    ) -> PaymentEntry:
        self._set_outstanding(invoice, invoice.outstanding_amount - amount)
        self._entry_sequence += 1
        entry = PaymentEntry(
            name=f"PE-{self._entry_sequence:04d}",
            invoice_id=invoice.id,
            amount=amount,
            reference_no=reference_no,
            docstatus=DocStatus.SUBMITTED,
            kind=kind,
        )
        self._entries[entry.name] = entry
        return entry

    def _set_outstanding(self, invoice: Invoice, outstanding: Money) -> None:
        self._invoices[invoice.id] = replace(
            invoice,
            outstanding_amount=outstanding,
            modified=read_clock(self._clock),
        )

    def _require_invoice(self, invoice_id: str) -> Invoice:
        require_text(invoice_id, "invoice_id")
        with self._store_lock:
            invoice = self._invoices.get(invoice_id)
        if invoice is None:
            raise InvalidRequestError(f"unknown invoice {invoice_id}")
        return invoice


def _is_live(entry: PaymentEntry) -> bool:
    return entry.docstatus != DocStatus.CANCELLED


def _require_poster(principal: Principal, verb: str) -> None:
    if principal is not Principal.AGENT_POSTER:
        raise PermissionDeniedError(f"{principal} may not {verb} payment entries")
