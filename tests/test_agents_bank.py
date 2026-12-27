"""What an offer may claim from the seller's bank lines, and what a refusal leaves behind."""

from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from agents_stage import (
    BILLS,
    DAMAGED,
    LINE,
    SECOND,
    Spy,
    Stage,
    ask,
    from_bank,
    offer,
    say,
)
from conftest import BILL, BUYER_CO, NOW, OUTSTANDING, SELLER_CO, TERMS, Clock, make_invoice
from hypothesis import example, given, settings
from hypothesis import strategies as st

from remit.agents import Move, MoveKind
from remit.agreement import OFFER_LIFETIME, Agreements, Member, Role, Side, Terms
from remit.erp import StandInErp
from remit.money import Money
from remit.people import BillSides
from remit.records import CompanyRecords

FULL = from_bank(LINE.amount)


@pytest.fixture
def stage(tmp_path, clock):
    return Stage(tmp_path / "remit.db", clock)


@pytest.mark.parametrize("terms", [Terms(), DAMAGED], ids=["nothing off", "damaged"])
def test_offer_with_nothing_paid_earlier_needs_no_bank_line(stage, terms):
    empty = CompanyRecords(bank=(), items=(), notes=())
    stage.records = {SELLER_CO: empty, BUYER_CO: empty}

    assert stage.runner(Spy(offer(terms))).step(BILL) is True

    assert stage.offered().terms == terms


@pytest.mark.parametrize(
    ("fate", "counts"),
    [
        ("open", True),
        ("agreed", True),
        ("rejected", False),
        ("expired", False),
        ("replaced", False),
    ],
)
def test_only_open_and_agreed_offers_on_other_bills_use_the_bank_line(stage, fate, counts):
    seller, buyer = stage.owner(Side.SELLER, SECOND), stage.owner(Side.BUYER, SECOND)
    other = stage.agreements.offer(seller, FULL)
    if fate == "agreed":
        stage.agreements.approve(seller, other.id)
        stage.agreements.approve(buyer, other.id)
    elif fate == "rejected":
        stage.agreements.reject(buyer, other.id)
    elif fate == "expired":
        stage.clock.now += OFFER_LIFETIME
    elif fate == "replaced":
        stage.agreements.offer(seller, Terms())

    stage.runner(Spy(offer(FULL))).step(BILL)

    assert (stage.offered() is None) is counts


@pytest.mark.parametrize("reference", ["UTR-AAA-SORTS-FIRST", "UTR-ZZZ-SORTS-LAST"])
def test_another_bills_claim_on_a_different_bank_line_does_not_count(stage, reference):
    other = from_bank(LINE.amount, reference)
    stage.agreements.offer(stage.owner(Side.SELLER, SECOND), other)

    stage.runner(Spy(offer(FULL))).step(BILL)

    assert stage.offered().terms == FULL


def test_bills_own_older_offer_does_not_count_against_it(stage, clock):
    older = stage.agreements.offer(stage.owner(Side.BUYER), FULL)
    clock.now += timedelta(seconds=1)

    stage.runner(Spy(offer(FULL))).step(BILL)

    assert stage.offered().id != older.id
    assert stage.offered().terms == FULL


@pytest.mark.parametrize("other_seller", ["Aaa Test Supplies", "Zzz Test Supplies"])
def test_bill_where_the_company_is_the_buyer_does_not_use_its_bank_line(stage, other_seller):
    bill = "BILL-104"
    stage.people.add_bill(BillSides(bill, other_seller, SELLER_CO))
    invoices = [make_invoice(n, OUTSTANDING) for n in (*BILLS, bill)]
    stage.erp = StandInErp(clock=stage.clock, invoices=invoices)
    stage.agreements = Agreements(stage.path, erp=stage.erp, clock=stage.clock)
    stage.agreements.offer(Member(bill, Side.SELLER, Role.OWNER, "omar"), FULL)

    stage.runner(Spy(offer(FULL))).step(BILL)

    assert stage.offered().terms == FULL


TOO_LONG = "x" * 2001


@pytest.mark.parametrize(
    "move",
    [
        say(TOO_LONG),
        ask(TOO_LONG),
        offer(DAMAGED, TOO_LONG),
        offer(Terms(taken_off=Money(OUTSTANDING.paise + 1), reason="Too much")),
        Move(MoveKind.OFFER, "An offer without terms"),
    ],
    ids=["long say", "long question", "long offer words", "takes off too much", "no terms"],
)
def test_malformed_move_is_refused_and_changes_nothing(stage, move):
    brain = Spy(move, say("after"))
    runner = stage.runner(brain)

    assert runner.step(BILL) is True
    assert (stage.room(), stage.private(Side.SELLER), stage.offered()) == ((), (), None)

    runner.step(BILL)
    assert brain.views[-1].last_refusal == "invalid_move"


def test_offer_that_loses_to_an_agreement_is_dropped_without_a_refusal(stage):
    class Overtaken(Spy):
        def room_move(self, view):
            if not self.views:
                made = stage.agreements.offer(stage.owner(Side.SELLER), TERMS)
                for side in Side:
                    stage.agreements.approve(stage.owner(side), made.id)
            return super().room_move(view)

    runner = stage.runner(Overtaken(offer(DAMAGED)))

    assert runner.step(BILL) is False

    assert stage.room() == ()
    assert stage.offered().terms == TERMS
    assert "refused" not in {e.kind for e in stage.agreements.history(stage.owner(Side.SELLER))}


def test_refusal_is_told_only_to_that_agent_until_an_offer_is_accepted(stage, clock):
    stage.limit(Side.SELLER, Money(20_000_00))
    seller = Spy(offer(TERMS, "too low"), offer(DAMAGED, "accepted"))
    buyer = Spy(say("first"), say("second"))
    runner = stage.runner(seller, buyer)

    runner.step(BILL)
    assert (stage.room(), stage.offered()) == ((), None)

    stage.post(Side.SELLER)
    assert runner.step(BILL) is True
    assert buyer.views[0].last_refusal is None
    clock.now += timedelta(seconds=60)
    assert runner.step(BILL) is True
    assert seller.views[1].last_refusal == "over_limit"
    assert runner.step(BILL) is True
    assert runner.step(BILL) is False
    assert seller.views[2].last_refusal is None
    assert "too low" not in [m.text for m in stage.room()]


amounts = st.sampled_from(
    [1, 10_000_00, 20_000_00, LINE.amount.paise, LINE.amount.paise + 1]
) | st.integers(1, 40_000_00)


@settings(max_examples=25, deadline=None)
@given(asks=st.lists(st.tuples(st.sampled_from((BILL, SECOND)), amounts), min_size=1, max_size=3))
@example(asks=[(BILL, 20_000_00), (SECOND, 10_000_00), (BILL, 20_000_01)])
@example(asks=[(BILL, 30_000_00), (BILL, 30_000_00), (SECOND, 1)])
def test_bank_line_is_never_promised_twice(asks):
    with TemporaryDirectory() as folder:
        stage = Stage(Path(folder) / "remit.db", Clock(NOW))
        runner = stage.runner(Spy(*(offer(from_bank(Money(paise))) for _, paise in asks)))
        promised: dict[str, int] = {}
        for bill, paise in asks:
            stage.post(Side.BUYER, bill=bill)  # leaves the seller's agent the only one to move
            elsewhere = sum(used for other, used in promised.items() if other != bill)
            if paise <= LINE.amount.paise - elsewhere:
                promised[bill] = paise

            runner.step(bill)

            made = stage.offered(bill)
            assert (0 if made is None else made.terms.paid_earlier.paise) == promised.get(bill, 0)
