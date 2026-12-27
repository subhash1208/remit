"""Recording and closing over HTTP, the payment link's privacy and the stream."""

import pytest
from conftest import BILL, BUYER, MARK, SELLER, assert_error, events, say, snapshot
from settlement_stage import (
    CLOSE,
    STREAM,
    TOTAL,
    advance,
    agree,
    books,
    close,
    escalated,
    link,
    link_issued,
    paid,
    pay,
)

from remit.agreement import Member, Role
from remit.errors import Fault
from remit.people import Language, Person
from remit.rooms import Channel


def test_close_over_http_is_seller_only(world, seller, buyer):
    paid(world)

    assert_error(buyer.post(CLOSE), 403, "not_allowed")
    assert books(world) == [(TOTAL, 0), (TOTAL, 0)]

    assert seller.post(CLOSE).is_success
    assert seller.post(CLOSE).is_success  # pressed twice

    assert books(world) == [(0, 3), (0, 3)]
    assert snapshot(buyer)["settlement"]["state"] == "CLOSED"
    assert_error(buyer.post(CLOSE), 403, "not_allowed")


@pytest.mark.parametrize(
    "reach",
    [lambda world: None, agree, link_issued, escalated],
    ids=["new", "agreed", "link issued", "escalated"],
)
def test_close_in_the_wrong_state_is_not_ready(world, seller, buyer, reach):
    reach(world)
    before = (snapshot(seller), books(world))

    assert_error(seller.post(CLOSE), 409, "not_ready")
    assert_error(buyer.post(CLOSE), 403, "not_allowed")

    assert (snapshot(seller), books(world)) == before


def test_close_without_the_right_to_reach_the_bill_records_nothing(world, seller):
    paid(world)
    world.services.people.add_person(Person("omar", "Omar Test", "Third Test Co", Language.EN))

    assert_error(world.sign_in("omar").post(CLOSE), 404, "not_found")
    assert_error(seller.post("/api/bills/BILL-999/close"), 404, "not_found")
    assert_error(world.browser().post(CLOSE), 401, "no_session")
    evil = {"origin": "https://evil.example"}
    assert_error(seller.post(CLOSE, headers=evil), 403, "wrong_origin")

    assert books(world) == [(TOTAL, 0), (TOTAL, 0)]


@pytest.mark.parametrize("company", ["erp", "buyer_erp"])
@pytest.mark.parametrize("fault", list(Fault))
def test_close_when_an_erp_fails_is_try_again_and_records_once(world, seller, company, fault):
    paid(world)
    getattr(world, company).inject_fault("record_payment", fault)

    assert_error(seller.post(CLOSE), 503, "try_again")
    assert snapshot(seller)["settlement"]["state"] == "PAID_PENDING_POSTING"
    assert seller.post(CLOSE).is_success

    assert books(world) == [(0, 3), (0, 3)]


def test_payment_link_is_absent_from_the_sellers_snapshot(world, seller, buyer):
    link_issued(world)
    issued = link(world)

    assert snapshot(buyer)["settlement"]["pay_url"] == issued.short_url
    assert snapshot(seller)["settlement"]["pay_url"] is None

    for response in (
        seller.get(f"/api/bills/{BILL}"),
        seller.get("/api/bills"),
        seller.get(STREAM),
        seller.post(CLOSE),
    ):
        assert issued.short_url not in response.text
        assert issued.id not in response.text


@pytest.mark.parametrize("hidden", [SELLER, BUYER], ids=["seller's", "buyer's"])
def test_settlement_views_do_not_change_with_the_other_sides_private_work(
    world, seller, buyer, hidden
):
    owner, viewer = (seller, buyer) if hidden is SELLER else (buyer, seller)
    agent = Member(BILL, hidden.side, Role.AGENT, "hidden-agent")

    def look():
        return [viewer.get(path).content for path in (f"/api/bills/{BILL}", "/api/bills")]

    for number, step in enumerate((link_issued, pay, close)):
        step(world)
        before = look()

        assert say(owner, f"{MARK} mine", "private").status_code == 201
        world.services.rooms.post(agent, Channel.PRIVATE, f"{MARK} question")
        limit = owner.put(f"/api/bills/{BILL}/limit", json={"paise": 4_567_890 + number})
        assert limit.status_code == 204

        assert look() == before


def after_the_streams_first_reading(world, monkeypatch, action):
    """Run `action` once, after the stream has read all three of its numbers."""
    unread = {"agreements", "rooms", "settlement"}
    ran = []

    def watch(name):
        target = getattr(world.services, name)
        real = target.visible_seq

        def visible_seq(*args, **kwargs):
            seq = real(*args, **kwargs)
            unread.discard(name)
            if not unread and not ran:
                ran.append(True)
                action()
            return seq

        monkeypatch.setattr(target, "visible_seq", visible_seq)

    for name in sorted(unread):
        watch(name)
    return ran


@pytest.mark.parametrize("person", ["kiran", "meera"])
def test_stream_reports_a_settlement_step(world, monkeypatch, person):
    agree(world)
    client = world.sign_in(person)
    ran = after_the_streams_first_reading(world, monkeypatch, lambda: advance(world))

    data = events(client.get(STREAM))

    assert ran, "the stream never read settlement.visible_seq"
    assert data == ['{"changed":true}']
