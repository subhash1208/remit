"""FR1.8 and FR1.11: why a bill is escalated, and what a failing or finished one saves."""

from dataclasses import replace
from datetime import timedelta

import pytest
from conftest import BILL, BUYER, SELLER, TERMS
from settlement_stage import NOTHING_LEFT, TOTAL, advance, agree, link, link_issued, paid

from remit.case import CaseState
from remit.erp import Principal
from remit.errors import Fault, UpstreamError
from remit.money import Money
from remit.razorpay import LinkPayment, LinkStatus
from remit.settlement_steps import StepLog

WEEK = timedelta(days=7)
WHOSE_BOOKS = [("erp", "bill_changed"), ("buyer_erp", "books_differ")]


def pay_elsewhere(erp):
    entry = erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=BILL, amount=Money(100), reference_no="pay_elsewhere"
    )
    return entry.name


def steps(tmp_path, clock):
    return StepLog(tmp_path / "remit.db", clock=clock).read(BILL)


def state(world):
    return world.services.settlement.view(BUYER).state


def altered(world, monkeypatch, **changes):
    """Read the first link back with `changes`, for shapes the simulator cannot make."""
    found = replace(link(world), **changes)
    monkeypatch.setattr(world.razorpay, "fetch_by_reference_id", lambda reference_id: found)


@pytest.mark.parametrize("terms", [TERMS, NOTHING_LEFT], ids=["to pay", "nothing to pay"])
@pytest.mark.parametrize(("books", "code"), WHOSE_BOOKS)
def test_advance_wrong_books_escalates_saying_whose(world, tmp_path, clock, books, code, terms):
    agree(world, terms)
    pay_elsewhere(getattr(world, books))

    advance(world)

    assert steps(tmp_path, clock)[-1].body["code"] == code
    assert state(world) is CaseState.ESCALATED
    assert world.razorpay.link_count == 0


@pytest.mark.parametrize(("books", "code"), WHOSE_BOOKS)
def test_advance_found_link_with_changed_books_is_never_shown(world, tmp_path, clock, books, code):
    agree(world)
    world.razorpay.inject_fault("create_link", Fault.TIMEOUT_AFTER_APPLY)
    with pytest.raises(UpstreamError):
        advance(world)
    pay_elsewhere(getattr(world, books))

    advance(world)

    saved = steps(tmp_path, clock)
    assert saved[-1].body["code"] == code
    assert not [step for step in saved if "url" in step.body]
    assert world.razorpay.link_count == 1


@pytest.mark.parametrize(
    ("captured", "refunded"), [(True, 0), (False, 0), (True, TOTAL)], ids=["paid", "held", "back"]
)
def test_advance_expired_link_holding_any_payment_is_not_replaced(
    world, tmp_path, clock, monkeypatch, captured, refunded
):
    link_issued(world)
    payment = LinkPayment("pay_test_1", Money(100), captured, Money(refunded))
    altered(world, monkeypatch, status=LinkStatus.EXPIRED, payments=(payment,))

    advance(world)

    assert steps(tmp_path, clock)[-1].body["code"] == "unexpected_payment"
    assert state(world) is CaseState.ESCALATED
    assert world.razorpay.link_count == 1


@pytest.mark.parametrize("status", [LinkStatus.CANCELLED, LinkStatus.PARTIALLY_PAID])
def test_advance_dead_link_records_its_status(world, tmp_path, clock, monkeypatch, status):
    link_issued(world)
    altered(world, monkeypatch, status=status)

    advance(world)

    assert steps(tmp_path, clock)[-1].body["code"] == f"link_{status}"
    assert state(world) is CaseState.ESCALATED


def test_advance_after_payment_no_longer_checks_the_books(world):
    paid(world)
    for erp in (world.erp, world.buyer_erp):
        erp.cancel_payment_entry(Principal.AGENT_POSTER, pay_elsewhere(erp))
    seq = world.services.settlement.visible_seq(BILL)

    advance(world)

    assert state(world) is CaseState.PAID_PENDING_POSTING
    assert world.services.settlement.visible_seq(BILL) == seq


@pytest.mark.parametrize("replacement", [False, True], ids=["first link", "replacement"])
def test_advance_retries_save_one_request_and_show_no_url(world, clock, replacement):
    if replacement:
        link_issued(world)
        clock.now += WEEK
    else:
        agree(world)
    settlement = world.services.settlement
    seqs = []
    for _ in range(2):
        world.razorpay.inject_fault("create_link", Fault.FAIL_BEFORE_APPLY)
        with pytest.raises(UpstreamError):
            advance(world)
        seqs.append(settlement.visible_seq(BILL))

    assert seqs[0] == seqs[1]
    assert settlement.view(BUYER).pay_url is None
    assert settlement.view(SELLER).pay_url is None

    advance(world)

    seq = 2 if replacement else 1
    found = world.razorpay.fetch_by_reference_id(f"{BILL}-{seq}")
    assert settlement.view(BUYER).pay_url == found.short_url
    assert world.razorpay.link_count == seq
