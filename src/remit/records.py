"""Made-up records a company's agent works from."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from remit.money import Money


@dataclass(frozen=True)
class BankLine:
    """One payment received."""

    reference: str
    amount: Money
    on: date
    payer: str


@dataclass(frozen=True)
class BillItem:
    """One line of goods."""

    name: str
    quantity: int
    price: Money


@dataclass(frozen=True)
class CompanyRecords:
    """One company's bank lines, goods and notes."""

    bank: tuple[BankLine, ...]
    items: tuple[BillItem, ...]
    notes: tuple[str, ...]
