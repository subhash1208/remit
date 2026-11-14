import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo

import pytest

from remit.erp import Contact, DocStatus, Invoice
from remit.money import Money

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 13, 13, 48, tzinfo=IST)
CUSTOMER = "Acme Test Traders"
REMAINDER = Money.from_rupees_str("18000")


@dataclass
class Clock:
    now: datetime

    def __call__(self) -> datetime:
        return self.now


class NoUtcOffset(tzinfo):
    """Names a zone but gives no UTC offset, so a datetime built with it is not aware."""

    def utcoffset(self, dt: datetime | None) -> None:
        return None


def make_invoice(
    invoice_id: str, outstanding: Money, docstatus: DocStatus = DocStatus.SUBMITTED
) -> Invoice:
    return Invoice(
        id=invoice_id,
        outstanding_amount=outstanding,
        modified=NOW,
        docstatus=docstatus,
        contact=Contact(name="Asha Test", email="accounts@example.test"),
    )


def request_link(
    razorpay,
    *,
    invoice="SINV-0001",
    seq=1,
    amount=REMAINDER,
    expire_by=NOW + timedelta(hours=1),
):
    return razorpay.create_link(
        invoice=invoice,
        seq=seq,
        amount=amount,
        customer_name=CUSTOMER,
        expire_by=expire_by,
    )


def race(workers: int, attempt: Callable[[int], object]) -> list[object]:
    """Start `workers` threads at once; each result is the return value or the exception."""
    barrier = threading.Barrier(workers)
    results: list[object] = [None] * workers

    def run(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            results[index] = attempt(index)
        except Exception as exc:
            results[index] = exc

    threads = [threading.Thread(target=run, args=(index,)) for index in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not any(thread.is_alive() for thread in threads), "a racing thread hung"
    return results


@pytest.fixture
def clock() -> Clock:
    return Clock(NOW)


@pytest.fixture
def fast_thread_switching() -> Iterator[None]:
    previous = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    yield
    sys.setswitchinterval(previous)
