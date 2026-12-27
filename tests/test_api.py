import json
import time
from datetime import datetime, timedelta

import pytest
from conftest import (
    BILL,
    BILL_CALLS,
    BUYER,
    BUYER_CO,
    JSON,
    MARK,
    NOW,
    OUTSTANDING,
    SELLER,
    SELLER_AGENT,
    SELLER_CO,
    TERMS,
    assert_error,
    decide,
    during_stream,
    events,
    make_invoice,
    race,
    say,
    snapshot,
)
from fastapi.testclient import TestClient

from remit.agreement import AlreadyAgreedError, Member, OverLimitError, Role, Side, Terms
from remit.erp import Principal
from remit.errors import InvalidRequestError, UpstreamError, UpstreamTimeoutError
from remit.money import Money
from remit.people import BillSides
from remit.rooms import Channel

WRITES = [
    ("POST", "/api/join", {"invite": "{invite}"}),
    ("POST", "/api/join/confirm", {"invite": "{invite}", "code": "{code}"}),
    ("POST", "/api/leave", None),
    ("PUT", "/api/me/language", {"language": "te"}),
    ("POST", "/api/bills/BILL-101/messages", {"channel": "room", "text": "hello"}),
    ("PUT", "/api/bills/BILL-101/limit", {"paise": 100}),
    ("POST", "/api/bills/BILL-101/offers/{offer}/approve", None),
    ("POST", "/api/bills/BILL-101/offers/{offer}/reject", None),
]
SESSION_CALLS = [
    ("GET", "/api/me", None),
    ("GET", "/api/bills", None),
    ("PUT", "/api/me/language", {"language": "te"}),
    ("POST", "/api/leave", None),
    *[(method, f"/api/bills/{BILL}{tail}", body) for method, tail, body in BILL_CALLS],
]


def pay_a_thousand(erp):
    erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=BILL, amount=Money(1_000_00), reference_no="pay_A"
    )


# Joining and sessions


def test_join_then_read_my_bills(world, seller):
    assert seller.get("/api/me").json() == {
        "name": "Kiran Test",
        "company": SELLER_CO,
        "language": "en",
    }
    assert seller.get("/api/bills").json() == [
        {
            "bill_id": BILL,
            "other_company": BUYER_CO,
            "offer": None,
            "waiting_for": "agents",
            "state": "OPEN",
            "outstanding_paise": 48_000_00,
            "left_paise": 48_000_00,
            "reason": None,
        }
    ]


@pytest.mark.parametrize("path", ["/api/join", "/api/join/confirm"])
def test_a_bad_link_or_code_is_join_failed_and_sets_no_cookie(world, path):
    client = world.browser()
    body = {"invite": MARK} if path == "/api/join" else {"invite": MARK, "code": "000000"}

    response = client.post(path, json=body)

    assert_error(response, 400, "join_failed")
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize(("method", "path", "body"), SESSION_CALLS)
def test_no_session_is_401(world, method, path, body):
    client = world.browser()
    assert_error(client.request(method, path, json=body), 401, "no_session")

    client.cookies.set("remit_session", "made-up")
    assert_error(client.request(method, path, json=body), 401, "no_session")
    assert world.services.rooms.messages(SELLER, Channel.ROOM) == ()


def test_session_ends_after_seven_days(seller, clock):
    clock.now = NOW + timedelta(days=7)

    assert_error(seller.get("/api/me"), 401, "no_session")


def test_leave_ends_the_session_on_the_server(world, seller):
    kept = seller.cookies["remit_session"]

    assert seller.post("/api/leave").status_code == 204

    replay = world.browser()
    replay.cookies.set("remit_session", kept)
    assert_error(replay.get("/api/me"), 401, "no_session")


@pytest.mark.parametrize(
    ("origin", "base_url", "secure"),
    [
        ("http://testserver", "http://testserver", False),
        ("https://testserver", "https://testserver", True),
        ("https://testserver", "http://testserver", True),
        ("http://testserver", "https://testserver", False),
    ],
)
def test_cookie_flags(world, origin, base_url, secure):
    client = TestClient(world.app(origin=origin), base_url=base_url)
    client.headers["origin"] = origin
    invite = world.services.people.invite("kiran")
    client.post("/api/join", json={"invite": invite})

    response = client.post("/api/join/confirm", json={"invite": invite, "code": world.codes[-1]})

    name_value, *attributes = response.headers["set-cookie"].split(";")
    flags = {attribute.strip().lower() for attribute in attributes}
    assert name_value.startswith("remit_session=")
    assert {"httponly", "samesite=strict", "path=/", "max-age=604800"} <= flags
    assert ("secure" in flags) is secure


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_description_is_not_served(seller, path):
    assert seller.get(path).status_code == 404


# Other bills, other sites


@pytest.mark.parametrize(("method", "tail", "body"), BILL_CALLS)
def test_other_bill_is_404_like_a_missing_one(world, seller, method, tail, body):
    other = seller.request(method, f"/api/bills/BILL-OTHER{tail}", json=body)
    missing = seller.request(method, f"/api/bills/BILL-999{tail}", json=body)

    assert_error(other, 404, "not_found")
    assert (missing.status_code, missing.content) == (other.status_code, other.content)
    outsider = Member("BILL-OTHER", Side.SELLER, Role.OWNER, "kiran")
    assert world.services.rooms.messages(outsider, Channel.ROOM) == ()
    assert world.services.agreements.history(outsider) == ()


@pytest.mark.parametrize(
    "origin",
    [None, "null", "https://evil.example", "http://testserver.evil.example", "https://testserver"],
)
@pytest.mark.parametrize(("method", "path", "body"), WRITES)
def test_write_from_another_site_is_403(world, seller, method, path, body, origin):
    offer = world.offer()
    invite = world.services.people.invite("kiran")
    world.services.people.request_code(invite)
    values = {"invite": invite, "code": world.codes[-1], "offer": offer.id}
    sent = len(world.codes)
    del seller.headers["origin"]
    if origin is not None:
        seller.headers["origin"] = origin
    if body is not None:
        body = {k: v.format(**values) if isinstance(v, str) else v for k, v in body.items()}

    response = seller.request(method, path.format(**values), json=body)

    assert_error(response, 403, "wrong_origin")
    assert "set-cookie" not in response.headers
    assert len(world.codes) == sent
    assert seller.get("/api/me").json()["language"] == "en"
    assert world.services.rooms.messages(SELLER, Channel.ROOM) == ()
    assert world.services.agreements.current(SELLER) == offer
    assert snapshot(seller)["limit_paise"] is None
    assert world.services.people.confirm(invite, values["code"])  # the code was not used up


# Snapshot and privacy


def test_snapshot_has_exactly_the_agreed_fields(world, seller):
    offer = world.offer()
    assert say(seller, "<b>పెట్టె</b>").status_code == 201

    seen = snapshot(seller)

    at, expires_at = seen["room"][0].pop("at"), seen["offer"].pop("expires_at")
    assert datetime.fromisoformat(at) == NOW
    assert datetime.fromisoformat(expires_at) == offer.expires_at
    (event,) = seen.pop("history")
    assert datetime.fromisoformat(event.pop("at")) == NOW
    assert event == {
        "kind": "offered",
        "side": "seller",
        "role": "owner",
        "actor_id": "kiran",
        "offer_id": offer.id,
        "amount_paise": 15_000_00,
    }
    assert seen == {
        "bill_id": BILL,
        "my_side": "seller",
        "my_company": SELLER_CO,
        "other_company": BUYER_CO,
        "offer": {
            "id": offer.id,
            "outstanding_paise": 48_000_00,
            "paid_earlier_paise": 30_000_00,
            "bank_reference": "UTR-TEST-1",
            "taken_off_paise": 3_000_00,
            "reason": "One box arrived damaged",
            "to_pay_paise": 15_000_00,
            "made_by": "seller",
            "status": "open",
            "approved_by": [],
        },
        "limit_paise": None,
        "room": [
            {
                "side": "seller",
                "role": "owner",
                "author_id": "kiran",
                "author": "Kiran Test",
                "text": "<b>పెట్టె</b>",
            }
        ],
        "private": [],
        "waiting_for": "you",
        "settlement": {"state": "OPEN", "pay_url": None, "paid_paise": 0},
        "outstanding_paise": 48_000_00,
        "left_paise": 48_000_00,
    }


def test_snapshot_never_holds_the_other_sides_private_data(world, seller, buyer):
    before = (buyer.get(f"/api/bills/{BILL}").content, buyer.get("/api/bills").content)

    assert say(seller, f"{MARK} floor is low", "private").status_code == 201
    limit = seller.put(f"/api/bills/{BILL}/limit", json={"paise": 4_567_891})
    assert limit.status_code == 204
    with pytest.raises(OverLimitError):
        world.services.agreements.offer(
            SELLER_AGENT, Terms(taken_off=OUTSTANDING - Money(1_234_567), reason=MARK)
        )

    mine = snapshot(seller)
    assert mine["limit_paise"] == 4_567_891
    assert [m["text"] for m in mine["private"]] == [f"{MARK} floor is low"]
    assert [e["kind"] for e in mine["history"]] == ["limit_set", "refused"]
    after = (buyer.get(f"/api/bills/{BILL}").content, buyer.get("/api/bills").content)
    assert after == before


def test_limit_is_my_sides_newest_one(seller, buyer):
    for client, paise in ((seller, 500), (buyer, 900), (seller, 0)):
        assert client.put(f"/api/bills/{BILL}/limit", json={"paise": paise}).status_code == 204

    assert (snapshot(seller)["limit_paise"], snapshot(buyer)["limit_paise"]) == (0, 900)


def test_extra_fields_cannot_change_who_is_writing(world, buyer):
    body = {"channel": "room", "text": "hi", "side": "seller", "role": "agent", "author_id": "x"}

    response = buyer.post(f"/api/bills/{BILL}/messages", json=body)

    assert response.status_code in (201, 422)
    for message in world.services.rooms.messages(BUYER, Channel.ROOM):
        assert (message.side, message.role, message.author_id) == (Side.BUYER, Role.OWNER, "meera")


def test_posting_returns_no_message_id(seller):
    response = say(seller, "hello")

    assert response.status_code == 201
    assert not response.content or "id" not in (response.json() or {})


def test_language_can_be_changed(seller):
    assert seller.put("/api/me/language", json={"language": "te"}).status_code == 204

    assert seller.get("/api/me").json()["language"] == "te"


# Bad input


@pytest.mark.parametrize(
    "raw",
    [f"{{{MARK}", f'"{MARK}"', f'{{"unexpected": "{MARK}"}}', "[]", "null", ""],
)
@pytest.mark.parametrize(
    ("method", "path"), [(method, path) for method, path, body in WRITES if body is not None]
)
def test_malformed_body_is_invalid_and_not_echoed(seller, method, path, raw):
    response = seller.request(method, path, content=raw, headers=JSON)

    assert_error(response, 422, "invalid")


@pytest.mark.parametrize("paise", ["-1", '"100"', "1.5", "100.0", "true", "false", "null"])
def test_limit_that_is_not_whole_paise_is_invalid(world, seller, paise):
    response = seller.put(f"/api/bills/{BILL}/limit", content=f'{{"paise": {paise}}}', headers=JSON)

    assert_error(response, 422, "invalid")
    assert world.services.agreements.history(SELLER) == ()


@pytest.mark.parametrize(
    "body",
    [
        '{"channel": "room", "text": "  \\n"}',
        '{"channel": "room", "text": "' + "x" * 2001 + '"}',
        '{"channel": "room", "text": "' + "x" * 5000 + '"}',
        '{"channel": "room", "text": 5}',
        '{"channel": "room", "text": "\\ud800"}',
        '{"channel": "everyone", "text": "hi"}',
    ],
)
def test_bad_message_is_invalid(world, seller, body):
    response = seller.post(f"/api/bills/{BILL}/messages", content=body, headers=JSON)

    assert_error(response, 422, "invalid")
    assert world.services.rooms.messages(SELLER, Channel.ROOM) == ()


@pytest.mark.parametrize("offer_id", ["0", "-1", "999", str(2**63), str(10**40), "abc", "1.5"])
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_bad_offer_id_is_invalid(world, seller, offer_id, action):
    offer = world.offer()

    assert_error(decide(seller, offer_id, action), 422, "invalid")
    assert world.services.agreements.current(SELLER) == offer


def test_language_that_is_not_offered_is_invalid(seller):
    assert_error(seller.put("/api/me/language", json={"language": "fr"}), 422, "invalid")


# Offers


@pytest.mark.parametrize("channel", ["room", "private"])
def test_typing_approved_changes_nothing(world, seller, buyer, channel):
    world.offer()

    assert say(seller, "approved", channel).status_code == 201
    assert say(buyer, "approved", channel).status_code == 201

    offer = snapshot(seller)["offer"]
    assert (offer["status"], offer["approved_by"]) == ("open", [])


def test_both_owners_approve_over_http(world, seller, buyer):
    offer = world.offer()

    first = decide(seller, offer.id)
    assert first.status_code == 200
    assert (first.json()["status"], first.json()["approved_by"]) == ("open", ["seller"])
    second = decide(buyer, offer.id)

    assert second.status_code == 200
    assert second.json()["status"] == "agreed"
    assert second.json()["approved_by"] == ["buyer", "seller"]
    assert second.json() == snapshot(seller)["offer"]


def test_waiting_for_follows_who_still_has_to_approve(world, seller, buyer):
    def waiting():
        result = []
        for client in (seller, buyer):
            (bill,) = client.get("/api/bills").json()
            assert bill["waiting_for"] == snapshot(client)["waiting_for"]
            assert bill["offer"] == snapshot(client)["offer"]
            result.append(bill["waiting_for"])
        return result

    assert waiting() == ["agents", "agents"]
    offer = world.offer()
    assert waiting() == ["you", "you"]
    decide(seller, offer.id)
    assert waiting() == ["other", "you"]
    decide(buyer, offer.id)
    assert waiting() == ["nobody", "nobody"]


def test_waiting_for_takes_the_side_from_each_bill(world, seller, buyer, monkeypatch):
    world.services.people.add_bill(BillSides("BILL-102", seller=BUYER_CO, buyer=SELLER_CO))
    monkeypatch.setattr(world.erp, "get_invoice", lambda bill: make_invoice(bill, OUTSTANDING))
    deals = world.services.agreements
    for bill in (BILL, "BILL-102"):
        # Kiran sells BILL and buys BILL-102; only Kiran approves either offer.
        side = Side.SELLER if bill == BILL else Side.BUYER
        kiran = Member(bill, side, Role.OWNER, "kiran")
        deals.approve(kiran, deals.offer(kiran, TERMS).id)

    for client, expected in ((seller, "other"), (buyer, "you")):
        listed = client.get("/api/bills").json()
        assert [(b["bill_id"], b["waiting_for"]) for b in listed] == [
            (BILL, expected),
            ("BILL-102", expected),
        ]


def test_waiting_for_is_agents_after_a_rejection(world, seller, buyer):
    offer = world.offer()

    response = decide(buyer, offer.id, "reject")

    assert (response.status_code, response.json()["status"]) == (200, "rejected")
    assert snapshot(seller)["waiting_for"] == "agents"
    assert_error(decide(seller, offer.id), 409, "offer_closed", status="rejected")


def test_waiting_for_is_agents_after_expiry(world, clock):
    offer = world.offer()
    clock.now = NOW + timedelta(days=6)
    seller = world.sign_in("kiran")
    clock.now = offer.expires_at

    assert snapshot(seller)["waiting_for"] == "agents"
    assert_error(decide(seller, offer.id), 409, "offer_closed", status="expired")


def test_changed_bill_returns_bill_changed(world, seller):
    offer = world.offer()
    pay_a_thousand(world.erp)

    assert_error(decide(seller, offer.id), 409, "bill_changed")
    assert snapshot(seller)["offer"]["approved_by"] == []


@pytest.mark.parametrize(
    "failure",
    [UpstreamTimeoutError(MARK), UpstreamError(MARK, retryable=True)],
)
def test_erp_failure_is_try_again(world, seller, monkeypatch, failure):
    offer = world.offer()

    def fail(invoice_id):
        raise failure

    monkeypatch.setattr(world.erp, "get_invoice", fail)

    assert_error(decide(seller, offer.id), 503, "try_again")
    assert world.services.agreements.current(SELLER) == offer


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        (AlreadyAgreedError(MARK), 409, "already_agreed"),
        (InvalidRequestError(MARK), 422, "invalid"),
    ],
)
def test_error_body_has_no_exception_text(world, seller, monkeypatch, failure, status, code):
    def fail(member, offer_id):
        raise failure

    monkeypatch.setattr(world.services.agreements, "approve", fail)

    assert_error(decide(seller, 1), status, code)


# Message limit


def test_message_limit_is_429(world):
    app = world.app()
    seller, second_device, buyer = (world.sign_in(who, app) for who in ("kiran", "kiran", "meera"))
    for number in range(30):
        client = (seller, second_device)[number % 2]
        assert say(client, f"m{number}", ("room", "private")[number % 2]).status_code == 201

    assert_error(say(seller, "one too many"), 429, "too_fast")
    assert_error(say(second_device, "one too many", "private"), 429, "too_fast")
    assert len(world.services.rooms.messages(SELLER, Channel.ROOM)) == 15
    assert say(buyer, "I can still write").status_code == 201


def test_message_limit_holds_for_requests_at_once(world, fast_thread_switching):
    app = world.app()
    cookie = world.sign_in("kiran", app).cookies["remit_session"]
    clients = [world.browser(app) for _ in range(40)]
    for client in clients:
        client.cookies.set("remit_session", cookie)

    results = race(40, lambda i: say(clients[i], "burst").status_code)

    assert sorted(results) == [201] * 30 + [429] * 10
    assert len(world.services.rooms.messages(SELLER, Channel.ROOM)) == 30


# Live stream


def test_stream_reports_a_room_message(world, buyer, monkeypatch):
    ran = during_stream(
        world, monkeypatch, lambda: world.services.rooms.post(SELLER, Channel.ROOM, "news")
    )

    data = events(buyer.get(f"/api/bills/{BILL}/stream"))

    assert ran
    assert [json.loads(line) for line in data] == [{"changed": True}]


def test_stream_reports_a_new_offer(world, buyer, monkeypatch):
    ran = during_stream(world, monkeypatch, world.offer)

    data = events(buyer.get(f"/api/bills/{BILL}/stream"))

    assert ran
    assert len(data) == 1


def test_stream_is_silent_for_the_other_sides_private_message(world, buyer, monkeypatch):
    def seller_works_privately():
        world.services.rooms.post(SELLER, Channel.PRIVATE, "only for me")
        world.services.agreements.set_limit(SELLER, OUTSTANDING)
        with pytest.raises(OverLimitError):
            world.services.agreements.offer(SELLER_AGENT, TERMS)

    ran = during_stream(world, monkeypatch, seller_works_privately)

    data = events(buyer.get(f"/api/bills/{BILL}/stream"))

    assert ran
    assert data == []


@pytest.mark.parametrize("ending", ["signed out", "expired"])
def test_stream_ends_when_the_session_does(world, clock, monkeypatch, ending):
    app = world.app(stream_seconds=2.5)
    buyer = world.sign_in("meera", app)
    cookie = buyer.cookies["remit_session"]

    def end():
        if ending == "expired":
            clock.now = NOW + timedelta(days=7)
        else:
            world.services.people.end_session(cookie)
        world.services.rooms.post(SELLER, Channel.ROOM, "after you left")

    ran = during_stream(world, monkeypatch, end)
    started = time.monotonic()

    data = events(buyer.get(f"/api/bills/{BILL}/stream"))

    assert ran
    assert data == []
    assert time.monotonic() - started < 2.2
