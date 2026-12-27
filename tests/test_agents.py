"""The plan's tests: agents talk and offer one move at a time, checked by the server."""

from dataclasses import fields
from datetime import timedelta

import pytest
from agents_stage import (
    BUYER_LINE,
    LINE,
    SECOND,
    Spy,
    Stage,
    ask,
    from_bank,
    offer,
    say,
)
from conftest import BILL, TERMS

from remit.agents import RoomView
from remit.agreement import EventKind, OfferStatus, Role, Side
from remit.money import Money
from remit.rooms import Channel

TICK = timedelta(microseconds=1)
QUIET = timedelta(seconds=60)


@pytest.fixture
def stage(tmp_path, clock):
    return Stage(tmp_path / "remit.db", clock)


def assert_refused(stage, side):
    """The side's move made no offer and posted nothing."""
    assert stage.offered() is None
    assert side not in stage.agent_sides()


def test_scripted_agents_reach_the_offer_for_bill_101(stage):
    stage.limit(Side.SELLER, Money(14_000_00))
    stage.limit(Side.BUYER, Money(16_000_00))
    seller = Spy(say("Bill 101 is still open"), offer(TERMS, "15,000 settles it"))
    buyer = Spy(say("We paid part and one box was damaged"), say("I will ask my owner"))
    runner = stage.runner(seller, buyer)

    assert [runner.step(BILL) for _ in range(5)] == [True, True, True, True, False]

    assert stage.agent_sides() == [Side.SELLER, Side.BUYER, Side.SELLER, Side.BUYER]
    assert stage.room()[2].text == "15,000 settles it"
    made = stage.offered()
    assert (made.to_pay, made.terms, made.made_by) == (Money(15_000_00), TERMS, Side.SELLER)
    assert (made.status, made.approved_by) == (OfferStatus.OPEN, frozenset())
    assert buyer.views[1].offer == made
    events = stage.agreements.history(stage.owner(Side.SELLER))
    assert [e.role for e in events if e.kind is EventKind.OFFERED] == [Role.AGENT]
    assert EventKind.APPROVED not in [e.kind for e in events]


def test_room_view_has_no_private_field():
    assert {field.name for field in fields(RoomView)} == {
        "side",
        "my_company",
        "other_company",
        "language",
        "outstanding",
        "records",
        "messages",
        "offer",
        "last_refusal",
    }


@pytest.mark.parametrize(
    ("side", "limit"), [(Side.SELLER, Money(15_000_01)), (Side.BUYER, Money(14_999_99))]
)
def test_offer_over_the_limit_is_not_posted(stage, side, limit):
    stage.limit(side, limit)
    brain = Spy(offer(TERMS), offer(TERMS))
    if side is Side.SELLER:
        runner = stage.runner(seller=brain)
    else:
        runner = stage.runner(seller=Spy(say()), buyer=brain)
        runner.step(BILL)

    runner.step(BILL)

    assert_refused(stage, side)
    runner.step(BILL)
    assert brain.views[1].last_refusal == "over_limit"


@pytest.mark.parametrize(
    ("terms", "reason"),
    [(TERMS, "over_limit"), (from_bank(Money(100), "UTR-TEST-404"), "payment_not_found")],
)
def test_refusal_reason_has_no_number(stage, terms, reason):
    stage.limit(Side.SELLER, Money(48_000_00))
    seller = Spy(offer(terms), say())
    runner = stage.runner(seller)

    runner.step(BILL)
    runner.step(BILL)

    assert seller.views[1].last_refusal == reason
    assert not any(char.isdigit() for char in seller.views[1].last_refusal)


@pytest.mark.parametrize(
    ("side", "reference"),
    [
        (Side.SELLER, "UTR-TEST-404"),
        (Side.SELLER, BUYER_LINE.reference),
        (Side.BUYER, BUYER_LINE.reference),
    ],
)
def test_unknown_payment_is_refused(stage, side, reference):
    terms = from_bank(Money(100), reference)
    brain = Spy(offer(terms), offer(terms))
    if side is Side.SELLER:
        runner = stage.runner(seller=brain)
    else:
        runner = stage.runner(seller=Spy(say()), buyer=brain)
        runner.step(BILL)

    runner.step(BILL)

    assert_refused(stage, side)
    runner.step(BILL)
    assert brain.views[1].last_refusal == "payment_not_found"


@pytest.mark.parametrize(
    ("amount", "accepted"),
    [(Money(1), True), (LINE.amount, True), (LINE.amount + Money(1), False)],
)
def test_payment_amount_must_match_the_bank_line(stage, amount, accepted):
    seller = Spy(offer(from_bank(amount)))

    stage.runner(seller).step(BILL)

    made = stage.offered()
    assert (made is not None) is accepted
    if accepted:
        assert made.terms.paid_earlier == amount
    else:
        assert stage.room() == ()


def test_one_payment_cannot_be_used_twice_across_bills(stage):
    full = offer(from_bank(LINE.amount))
    seller = Spy(full, offer(from_bank(Money(1))), say())
    runner = stage.runner(seller)

    runner.step(BILL)
    runner.step(SECOND)
    runner.step(SECOND)

    assert stage.offered(BILL).terms.paid_earlier == LINE.amount
    assert stage.offered(SECOND) is None
    assert seller.views[2].last_refusal == "payment_not_found"


def test_one_payment_can_be_split_across_two_bills(stage):
    first, rest = Money(20_000_00), Money(10_000_00)
    seller = Spy(offer(from_bank(first)), offer(from_bank(rest)))
    runner = stage.runner(seller)

    runner.step(BILL)
    runner.step(SECOND)

    assert stage.offered(BILL).terms.paid_earlier == first
    assert stage.offered(SECOND).terms.paid_earlier == rest


def test_third_refusal_hands_over_to_people(stage):
    stage.limit(Side.SELLER, Money(20_000_00))
    low, unknown = offer(TERMS), offer(from_bank(Money(100), "UTR-TEST-404"))
    good = offer(from_bank(Money(100)))
    seller = Spy(low, unknown, low, good, good)
    runner = stage.runner(seller)
    for _ in range(3):
        runner.step(BILL)
    assert stage.private(Side.SELLER) == ()

    assert runner.step(BILL) is True

    (question,) = stage.private(Side.SELLER)
    assert (question.side, question.role) == (Side.SELLER, Role.AGENT)
    assert (stage.offered(), stage.room(), stage.private(Side.BUYER)) == (None, (), ())
    assert runner.step(BILL) is False
    stage.post(Side.SELLER, Channel.PRIVATE, "Go on")
    assert runner.step(BILL) is True
    assert stage.offered() is not None  # the count of refusals starts again


def test_agent_waits_while_its_owner_is_talking(stage, clock):
    seller, buyer = Spy(say("from the seller")), Spy(say("from the buyer"))
    runner = stage.runner(seller, buyer)
    stage.post(Side.SELLER)
    clock.now += timedelta(seconds=30)
    stage.post(Side.SELLER)

    # The other side's agent is not held back by this owner.
    assert runner.step(BILL) is True
    assert (stage.agent_sides(), seller.views) == ([Side.BUYER], [])
    for wait in (timedelta(seconds=30), timedelta(seconds=30) - TICK):
        clock.now += wait
        assert runner.step(BILL) is False
    assert seller.views == []

    clock.now += TICK
    assert clock.now - stage.room()[1].at == QUIET
    assert runner.step(BILL) is True
    assert stage.agent_sides() == [Side.BUYER, Side.SELLER]


def test_agents_stop_after_six_messages(stage, clock):
    seller = Spy(*(say(f"seller {n}") for n in range(12)))
    buyer = Spy(*(say(f"buyer {n}") for n in range(12)))
    runner = stage.runner(seller, buyer)

    assert [runner.step(BILL) for _ in range(9)] == [True] * 6 + [False] * 3
    assert stage.agent_sides() == [Side.SELLER, Side.BUYER] * 3

    stage.post(Side.BUYER)
    clock.now += QUIET
    assert [runner.step(BILL) for _ in range(9)] == [True] * 6 + [False] * 3
    assert len(stage.agent_sides()) == 12


def test_agent_does_not_answer_itself(stage):
    seller = Spy(say("Hello"), ask())
    runner = stage.runner(seller)

    assert [runner.step(BILL) for _ in range(3)] == [True, False, False]

    assert len(seller.views) == 1
    assert [m.text for m in stage.room()] == ["Hello"]
    assert stage.private(Side.SELLER) == ()
