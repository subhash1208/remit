"""Takes the shared web world's bill to each step of settlement."""

import pytest
from conftest import BILL, BUYER, BUYER_CO, OUTSTANDING, SELLER, TERMS

from remit.agreement import Terms
from remit.erp import Principal
from remit.errors import Fault, UpstreamError
from remit.money import Money

CLOSE = f"/api/bills/{BILL}/close"
STREAM = f"/api/bills/{BILL}/stream"
TOTAL = OUTSTANDING.paise
TO_PAY = 15_000_00
NOTHING_LEFT = Terms(Money(45_000_00), "UTR-TEST-1", Money(3_000_00), "Damaged")


def agree(world, terms=TERMS):
    offer = world.offer(terms)
    world.services.agreements.approve(SELLER, offer.id)
    world.services.agreements.approve(BUYER, offer.id)


def advance(world):
    world.services.settlement.advance(BILL, BUYER_CO)


def link(world):
    return world.razorpay.fetch_by_reference_id(f"{BILL}-1")


def link_issued(world):
    agree(world)
    advance(world)


def pay(world):
    found = link(world)
    world.razorpay.simulate_customer_payment(found.id, found.amount)
    advance(world)


def paid(world):
    link_issued(world)
    pay(world)


def close(world):
    world.services.settlement.record_and_close(SELLER)


def closed(world):
    paid(world)
    close(world)


def link_failed(world):
    agree(world)
    world.razorpay.inject_fault("create_link", Fault.FAIL_BEFORE_APPLY)
    with pytest.raises(UpstreamError):
        advance(world)


def nothing_to_pay(world):
    agree(world, NOTHING_LEFT)
    advance(world)


def escalated(world):
    agree(world)
    world.erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=BILL, amount=Money(100), reference_no="pay_X"
    )
    advance(world)


def escalated_after_payment(world):
    """Paid, then the seller's books change, so recording hands the bill to people."""
    paid(world)
    world.erp.record_payment(
        Principal.AGENT_POSTER,
        invoice_id=BILL,
        amount=Money(TOTAL - 100),
        reference_no="pay_X",
    )
    close(world)


def books(world):
    """Each company's outstanding amount and number of live entries."""
    read = [erp.invoice_snapshot(BILL) for erp in (world.erp, world.buyer_erp)]
    return [(invoice.outstanding_amount.paise, len(entries)) for invoice, entries in read]
