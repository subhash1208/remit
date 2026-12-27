"""The demo's made-up data, the story its scripted agents play and settling bill 101."""

import pytest
from conftest import assert_error
from demo_stage import (
    BILL,
    SELLER_101,
    TO_PAY,
    approve_both,
    get,
    new_demo,
    offer,
    room,
    sign_in,
    step_until,
)
from settlement_stage import link, link_issued

from remit.erp import DocStatus
from remit.money import Money
from remit.rooms import Channel

OTHER_BILLS = {
    ("Patel Foods", 42_000_00, "checking_delivery"),
    ("City Mart", 32_500_00, "needs_tax_certificate"),
    ("Joshi & Sons", 12_000_00, "promised_friday"),
}


@pytest.fixture
def demo(tmp_path, clock):
    return new_demo(tmp_path / "demo", clock)


def test_demo_settles_bill_101_over_http(demo):
    seller, buyer = sign_in(demo, "kiran"), sign_in(demo, "meera")

    approve_both(demo, seller, buyer)
    step_until(demo, lambda: get(buyer)["settlement"]["pay_url"] is not None)
    pay_url = get(buyer)["settlement"]["pay_url"]

    assert pay_url.startswith("/demo/pay/")
    assert get(seller)["settlement"]["pay_url"] is None
    assert buyer.post(pay_url).is_success
    step_until(demo, lambda: get(seller)["settlement"]["state"] == "PAID_PENDING_POSTING")
    assert seller.post(f"/api/bills/{BILL}/close").is_success
    for _ in range(3):  # the background goes on after closing
        demo.step()

    for client in (seller, buyer):
        seen = get(client)
        assert seen["settlement"]["state"] == "CLOSED"
        assert seen["settlement"]["paid_paise"] == TO_PAY
        assert (seen["outstanding_paise"], seen["left_paise"]) == (0, 0)
    for erp in (demo.seller_erp, demo.buyer_erp):
        assert erp.get_invoice(BILL).outstanding_amount == Money(0)
    assert demo.razorpay.link_count == 1


def test_demo_routes_are_not_in_the_normal_app(world):
    link_issued(world)
    client = world.browser()
    pay = f"/demo/pay/{link(world).id}"

    assert_error(client.get("/demo/inbox"), 404, "not_found")
    assert_error(client.get(pay), 404, "not_found")
    assert client.post(pay).status_code in (404, 405)
    assert link(world).payments == ()


def test_build_demo_links_are_one_join_link_each_for_kiran_and_meera(demo):
    assert set(demo.links) == {"kiran", "meera"}
    for url in demo.links.values():
        assert url.startswith("http://testserver/join#")

    for person, company in (("kiran", "Kiran Traders"), ("meera", "Anand Stores")):
        me = sign_in(demo, person).get("/api/me").json()
        assert me["name"].lower().startswith(person)
        assert me["company"] == company


def test_build_demo_data_is_bill_101_and_three_other_stuck_bills(demo):
    listed = sign_in(demo, "kiran").get("/api/bills").json()
    by_id = {bill["bill_id"]: bill for bill in listed}

    assert len(listed) == len(by_id) == 4
    assert by_id[BILL]["other_company"] == "Anand Stores"
    assert by_id[BILL]["outstanding_paise"] == 48_000_00
    others = [bill for bill in listed if bill["bill_id"] != BILL]
    assert {
        (bill["other_company"], bill["outstanding_paise"], bill["reason"]) for bill in others
    } == OTHER_BILLS
    assert {bill["state"] for bill in listed} == {"OPEN"}
    buyers = sign_in(demo, "meera").get("/api/bills").json()
    assert [bill["bill_id"] for bill in buyers] == [BILL]


def test_build_demo_books_of_both_companies_hold_the_same_bills(demo):
    ids = [bill["bill_id"] for bill in sign_in(demo, "kiran").get("/api/bills").json()]

    assert demo.seller_erp is not demo.buyer_erp
    for bill_id in ids:
        seller, buyer = (erp.get_invoice(bill_id) for erp in (demo.seller_erp, demo.buyer_erp))
        assert seller.outstanding_amount == buyer.outstanding_amount
        assert seller.docstatus == buyer.docstatus == DocStatus.SUBMITTED


def test_step_scripted_agents_offer_15000_on_bill_101_and_never_approve(demo):
    seller = sign_in(demo, "kiran")
    step_until(demo, lambda: offer(demo) is not None)
    first = offer(demo)
    for _ in range(20):
        demo.step()

    seen = get(seller)["offer"]
    assert seen["id"] == first.id
    assert seen["status"] == "open"
    assert seen["approved_by"] == []
    assert seen["paid_earlier_paise"] == 30_000_00
    assert seen["taken_off_paise"] == 3_000_00
    assert seen["to_pay_paise"] == TO_PAY
    assert demo.razorpay.link_count == 0


def test_step_bills_without_a_script_keep_empty_rooms(demo):
    seller = sign_in(demo, "kiran")
    ids = [bill["bill_id"] for bill in seller.get("/api/bills").json()]
    for _ in range(20):
        demo.step()

    assert room(demo)
    for bill_id in ids:
        if bill_id != BILL:
            seen = get(seller, bill_id)
            assert (seen["room"], seen["private"], seen["offer"]) == ([], [], None)


def test_step_offer_below_the_sellers_limit_never_reaches_the_buyer(demo, tmp_path, clock):
    before = ()
    for _ in range(30):
        if offer(demo) is None:
            before = room(demo)
            demo.step()
    assert offer(demo) is not None
    offer_words = {message.text for message in room(demo)[len(before) :]}

    strict = new_demo(tmp_path / "strict", clock)
    seller, buyer = sign_in(strict, "kiran"), sign_in(strict, "meera")
    limit = seller.put(f"/api/bills/{BILL}/limit", json={"paise": 15_987_00})
    assert limit.status_code == 204
    for _ in range(30):
        strict.step()

    seen = get(buyer)
    assert seen["offer"] is None
    assert not {event["kind"] for event in seen["history"]} & {"offered", "refused"}
    assert not offer_words & {message["text"] for message in seen["room"]}
    assert "1598700" not in buyer.get(f"/api/bills/{BILL}").text
    assert "refused" in {event["kind"] for event in get(seller)["history"]}
    assert strict.services.rooms.messages(SELLER_101, Channel.ROOM)
