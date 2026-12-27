"""What each side's snapshot and bill list show: amounts, state, whose turn, authors, reasons."""

import pytest
from conftest import BILL, BUYER, BUYER_CO, SELLER, SELLER_AGENT, SELLER_CO, say, snapshot
from settlement_stage import (
    TO_PAY,
    TOTAL,
    agree,
    closed,
    escalated,
    escalated_after_payment,
    link,
    link_failed,
    link_issued,
    nothing_to_pay,
    paid,
)

from remit.agreement import Member, Role, Side, Terms
from remit.erp import Principal
from remit.money import Money
from remit.people import BillSides
from remit.rooms import Channel

BUYER_AGENT = Member(BILL, Side.BUYER, Role.AGENT, "buyer-agent")


def waiting(*clients):
    result = []
    for client in clients:
        (listed,) = client.get("/api/bills").json()
        assert listed["waiting_for"] == snapshot(client)["waiting_for"]
        result.append(listed["waiting_for"])
    return result


@pytest.mark.parametrize(
    ("reach", "state", "paid_paise", "outstanding", "left", "seller_waits", "buyer_waits"),
    [
        (lambda world: None, "OPEN", 0, TOTAL, TOTAL, "agents", "agents"),
        (lambda world: world.offer(), "OPEN", 0, TOTAL, TOTAL, "you", "you"),
        (agree, "OPEN", 0, TOTAL, TO_PAY, "nobody", "nobody"),
        (link_failed, "OPEN", 0, TOTAL, TO_PAY, "nobody", "nobody"),
        (link_issued, "LINK_ISSUED", 0, TOTAL, TO_PAY, "other", "you"),
        (paid, "PAID_PENDING_POSTING", TO_PAY, TOTAL, 0, "you", "other"),
        (nothing_to_pay, "PAID_PENDING_POSTING", 0, TOTAL, 0, "you", "other"),
        (closed, "CLOSED", TO_PAY, 0, 0, "nobody", "nobody"),
        # Nothing paid, so none of the agreed deal happened.
        (escalated, "ESCALATED", 0, TOTAL - 100, TOTAL - 100, "you", "you"),
        (escalated_after_payment, "ESCALATED", TO_PAY, 100, 0, "you", "you"),
    ],
    ids=[
        "new",
        "offered",
        "agreed",
        "link_failed",
        "link_issued",
        "paid",
        "nothing_to_pay",
        "closed",
        "escalated",
        "escalated_after_payment",
    ],
)
def test_each_side_sees_the_settlement_at_every_step(
    world, seller, buyer, reach, state, paid_paise, outstanding, left, seller_waits, buyer_waits
):
    reach(world)

    for client, side, waits in ((seller, "seller", seller_waits), (buyer, "buyer", buyer_waits)):
        seen = snapshot(client)
        (listed,) = client.get("/api/bills").json()
        shown = state == "LINK_ISSUED" and side == "buyer"
        assert seen["settlement"] == {
            "state": state,
            "pay_url": link(world).short_url if shown else None,
            "paid_paise": paid_paise,
        }
        assert listed["state"] == state
        for view in (seen, listed):
            assert (view["outstanding_paise"], view["waiting_for"]) == (outstanding, waits)
            assert view["left_paise"] == left


@pytest.mark.parametrize("agreed", [False, True], ids=["newer open", "newer agreed"])
@pytest.mark.parametrize("reach", [link_failed, link_issued], ids=["no link yet", "link issued"])
def test_left_and_to_pay_stay_with_the_saved_deal_when_a_newer_offer_exists(
    world, seller, buyer, reach, agreed
):
    assert world.services.settlement.view(SELLER).to_pay is None
    reach(world)
    world.erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=BILL, amount=Money(100), reference_no="pay_X"
    )
    newer = world.offer(Terms(taken_off=Money(999_00), reason="Damaged"))
    if agreed:
        for member in (SELLER, BUYER):
            world.services.agreements.approve(member, newer.id)

    for client in (seller, buyer):
        seen = snapshot(client)
        (listed,) = client.get("/api/bills").json()
        assert (seen["offer"]["id"], seen["offer"]["to_pay_paise"] != TO_PAY) == (newer.id, True)
        assert seen["left_paise"] == listed["left_paise"] == TO_PAY
    for member in (SELLER, BUYER):
        assert world.services.settlement.view(member).to_pay == Money(TO_PAY)


def test_waiting_for_is_you_until_the_owner_answers_their_agents_question(world, seller, buyer):
    world.services.rooms.post(SELLER_AGENT, Channel.ROOM, "Said to everyone")
    assert waiting(seller, buyer) == ["agents", "agents"]
    world.services.rooms.post(SELLER_AGENT, Channel.PRIVATE, "May I take it off?")
    assert waiting(seller, buyer) == ["you", "agents"]
    assert say(seller, "Yes", "private").status_code == 201
    assert waiting(seller, buyer) == ["agents", "agents"]
    world.services.rooms.post(BUYER_AGENT, Channel.PRIVATE, "Shall I ask for a week?")
    assert say(buyer, "Hello both").status_code == 201
    assert waiting(seller, buyer) == ["agents", "you"]


def test_waiting_for_is_you_when_a_question_follows_a_rejected_offer(world, seller, buyer):
    world.services.agreements.reject(BUYER, world.offer().id)

    world.services.rooms.post(SELLER_AGENT, Channel.PRIVATE, "Try another amount?")

    assert waiting(seller, buyer) == ["you", "agents"]


@pytest.mark.parametrize(
    ("reach", "expected"),
    [
        (lambda world: world.services.agreements.approve(SELLER, world.offer().id), "other"),
        (agree, "nobody"),
        (link_issued, "other"),
        (closed, "nobody"),
    ],
    ids=["open offer", "agreed", "link issued", "closed"],
)
def test_waiting_for_ignores_a_question_once_an_offer_stands(world, seller, reach, expected):
    reach(world)

    world.services.rooms.post(SELLER_AGENT, Channel.PRIVATE, "Anything else?")

    assert waiting(seller) == [expected]


def test_snapshot_messages_name_the_person_and_not_the_agent(world, seller, buyer):
    # The agent's id is a person's id on purpose: only the role decides.
    posing = Member(BILL, Side.SELLER, Role.AGENT, "kiran")
    say(seller, "one")
    world.services.rooms.post(posing, Channel.ROOM, "two")
    say(buyer, "three")
    world.services.rooms.post(SELLER_AGENT, Channel.PRIVATE, "four")
    say(seller, "five", "private")

    for client in (seller, buyer):
        room = snapshot(client)["room"]
        assert [(m["author"], m["text"]) for m in room] == [
            ("Kiran Test", "one"),
            (None, "two"),
            ("Meera Test", "three"),
        ]
        assert set(room[0]) == {"side", "role", "author_id", "author", "text", "at"}
    assert [m["author"] for m in snapshot(seller)["private"]] == [None, "Kiran Test"]


def test_bill_list_carries_the_stored_reason_key(world, seller):
    reason = "needs_tax_certificate"
    world.services.people.add_bill(BillSides("BILL-102", SELLER_CO, BUYER_CO, reason=reason))

    listed = seller.get("/api/bills").json()

    assert [(b["bill_id"], b["reason"]) for b in listed] == [(BILL, None), ("BILL-102", reason)]
