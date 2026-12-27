"""The web service under failure: errors, locks, limits, strangers and what each side can see."""

import json
import logging
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace

import fastapi.routing
import pytest
from conftest import (
    BILL,
    BILL_CALLS,
    BUYER,
    BUYER_CO,
    JSON,
    MARK,
    OUTSTANDING,
    SELLER,
    SELLER_AGENT,
    SELLER_CO,
    assert_error,
    decide,
    during_stream,
    events,
    say,
    snapshot,
)
from fastapi.testclient import TestClient

from remit import api
from remit.agreement import Member, OverLimitError, Role, Side, Terms
from remit.money import Money
from remit.people import BillSides, Language, Person
from remit.rooms import Channel

STREAM = f"/api/bills/{BILL}/stream"
MESSAGES = f"/api/bills/{BILL}/messages"
LIMIT = f"/api/bills/{BILL}/limit"


# Each side's view


def test_buyer_sees_the_seller_as_the_other_company(buyer):
    (listed,) = buyer.get("/api/bills").json()
    seen = snapshot(buyer)

    assert (seen["my_side"], seen["my_company"]) == ("buyer", BUYER_CO)
    assert seen["other_company"] == listed["other_company"] == SELLER_CO


def test_leave_tells_the_browser_to_drop_the_cookie(seller):
    response = seller.post("/api/leave")

    assert 'remit_session=""' in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert "remit_session" not in seller.cookies


# Unexpected errors


@pytest.mark.parametrize(
    "failure", [RuntimeError(MARK), KeyError(MARK), sqlite3.IntegrityError(MARK)]
)
def test_unexpected_error_is_500_without_its_text(world, monkeypatch, failure):
    app = world.app()
    cookie = world.sign_in("kiran", app).cookies["remit_session"]
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set("remit_session", cookie)

    def fail(member):
        raise failure

    monkeypatch.setattr(world.services.agreements, "current", fail)

    response = client.get(f"/api/bills/{BILL}")

    assert_error(response, 500, "server")
    assert MARK not in response.text + str(response.headers)


# A locked database


@pytest.fixture
def lock(tmp_path, monkeypatch):
    """Hold a real lock on the database; the service gives up after 50 ms instead of 10 s."""
    connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: connect(*a, **kw | {"timeout": 0.05}))
    held = []

    def take(mode="EXCLUSIVE"):
        db = connect(tmp_path / "remit.db", isolation_level=None, check_same_thread=False)
        db.execute(f"BEGIN {mode}")
        held.append(db)
        return closing(db)

    yield take
    for db in held:
        db.close()


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/join", {"invite": MARK}),
        ("POST", "/api/join/confirm", {"invite": MARK, "code": "000000"}),
        ("GET", "/api/me", None),
        ("GET", "/api/bills", None),
        *[(method, f"/api/bills/{BILL}{tail}", body) for method, tail, body in BILL_CALLS],
    ],
)
def test_locked_database_is_try_again(seller, lock, caplog, method, path, body):
    with lock(), caplog.at_level(logging.WARNING, logger="remit.api"):
        response = seller.request(method, path, json=body)

    assert_error(response, 503, "try_again")
    assert caplog.messages == ["request failed with OperationalError"]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", "/api/me/language", {"language": "te"}),
        ("POST", "/api/leave", None),
        ("POST", MESSAGES, {"channel": "room", "text": "hello"}),
        ("PUT", LIMIT, {"paise": 100}),
        ("POST", f"/api/bills/{BILL}/offers/1/approve", None),
        ("POST", f"/api/bills/{BILL}/offers/1/reject", None),
    ],
)
def test_write_against_a_busy_database_saves_nothing(world, seller, lock, method, path, body):
    offer = world.offer()

    with lock("IMMEDIATE"):  # readers proceed, writers cannot
        assert_error(seller.request(method, path, json=body), 503, "try_again")

    assert seller.get("/api/me").json()["language"] == "en"
    assert world.services.rooms.messages(SELLER, Channel.ROOM) == ()
    assert world.services.agreements.current(SELLER) == offer
    assert snapshot(seller)["limit_paise"] is None


def test_stream_ends_quietly_when_the_database_locks(world, lock, monkeypatch, caplog):
    monkeypatch.setattr(api, "_STREAM_TICK_SECONDS", 0.05)
    buyer = world.sign_in("meera", world.app(stream_seconds=5))
    ran = during_stream(world, monkeypatch, lock)
    started = time.monotonic()

    with caplog.at_level(logging.WARNING, logger="remit.api"):
        response = buyer.get(STREAM)

    assert ran
    assert events(response) == []
    assert response.text == ": open\n\n"
    assert time.monotonic() - started < 3
    assert caplog.messages == ["stream ended: the database is unavailable"]


# Keep-alive


def test_quiet_stream_sends_only_comment_lines(world, monkeypatch):
    assert fastapi.routing._PING_INTERVAL == 15  # FastAPI's own timer is what the plan relies on
    monkeypatch.setattr(fastapi.routing, "_PING_INTERVAL", 0.1)
    buyer = world.sign_in("meera", world.app(stream_seconds=0.5))

    response = buyer.get(STREAM)

    lines = [line for line in response.text.splitlines() if line]
    assert ": ping" in lines  # the opening comment alone must not satisfy this
    assert all(line.startswith(":") for line in lines)


@pytest.mark.parametrize("ping_seconds", [0.1, 15], ids=["pinging", "no ping due"])
def test_quiet_stream_opens_with_one_comment_line_before_any_keep_alive(
    world, monkeypatch, ping_seconds
):
    monkeypatch.setattr(fastapi.routing, "_PING_INTERVAL", ping_seconds)
    buyer = world.sign_in("meera", world.app(stream_seconds=0.5))

    response = buyer.get(STREAM)

    pings = response.text.count(": ping\n\n")
    assert response.text == ": open\n\n" + ": ping\n\n" * pings
    assert (pings > 0) == (ping_seconds < 0.5)
    assert events(response) == []


# The error shape


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
@pytest.mark.parametrize("path", ["/nope", "/api/nope", f"/api/bills/{BILL}/nope"])
def test_unknown_route_is_not_found(seller, method, path):
    assert_error(seller.request(method, path), 404, "not_found")


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/join"),
        ("DELETE", "/api/me"),
        ("POST", "/api/bills"),
        ("PATCH", LIMIT),
        ("GET", MESSAGES),
        ("PUT", STREAM),
        ("GET", f"/api/bills/{BILL}/close"),
        ("POST", "/"),
        ("DELETE", "/join"),
        ("POST", "/web/app.js"),
    ],
)
def test_wrong_method_is_not_allowed(seller, method, path):
    assert_error(seller.request(method, path), 405, "not_allowed")


@pytest.mark.parametrize(
    ("content", "content_type"),
    [
        (b"\xff\xfe\x00" + MARK.encode(), "application/json"),
        (b"[" * 65_536, "application/json"),  # the largest body that is still read
        (b'{"paise": ' + b"9" * 5000 + b"}", "application/json"),
        (f"paise=1&text={MARK}".encode(), "application/x-www-form-urlencoded"),
        (f"paise {MARK}".encode(), "text/plain"),
        (b"", None),
    ],
    ids=["not utf-8", "too deeply nested", "too many digits", "form", "text", "empty"],
)
@pytest.mark.parametrize(("method", "path"), [("PUT", LIMIT), ("POST", MESSAGES)])
def test_unreadable_body_is_invalid_and_saves_nothing(
    world, seller, method, path, content, content_type
):
    headers = {} if content_type is None else {"content-type": content_type}

    response = seller.request(method, path, content=content, headers=headers)

    assert_error(response, 422, "invalid")
    assert world.services.agreements.history(SELLER) == ()
    assert world.services.rooms.messages(SELLER, Channel.ROOM) == ()


# Message limit


@pytest.fixture
def now(monkeypatch):
    """The limiter's clock, set by hand: `now[0]` is the current second."""
    second = [1000.0]
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: second[0]))
    return second


def send(client, count):
    return [say(client, "hi").status_code for _ in range(count)]


def test_message_limit_frees_up_after_sixty_seconds(seller, now):
    assert send(seller, 30) == [201] * 30
    now[0] += 59.999
    assert send(seller, 1) == [429]
    now[0] = 1060.0
    assert send(seller, 1) == [201]


def test_message_limit_is_a_sliding_minute(seller, now):
    assert send(seller, 1) == [201]
    now[0] += 59
    assert send(seller, 29) == [201] * 29
    now[0] += 1  # only the first message has aged out
    assert send(seller, 2) == [201, 429]


def test_retrying_while_refused_keeps_a_sender_blocked(seller, now):
    send(seller, 30)
    now[0] += 30
    assert send(seller, 30) == [429] * 30
    now[0] += 30
    assert send(seller, 1) == [429]
    now[0] += 30
    assert send(seller, 1) == [201]


def test_attempts_with_a_bad_body_are_counted(world, seller, now):
    for _ in range(30):
        assert_error(seller.post(MESSAGES, content="{}", headers=JSON), 422, "invalid")

    assert_error(say(seller, "hi"), 429, "too_fast")
    assert world.services.rooms.messages(SELLER, Channel.ROOM) == ()


def test_message_limit_is_per_person_across_their_bills(world, now):
    world.services.people.add_person(Person("ravi", "Ravi Test", SELLER_CO, Language.EN))
    world.services.people.add_bill(BillSides("BILL-102", SELLER_CO, BUYER_CO))
    app = world.app()
    kiran, ravi, meera = (world.sign_in(who, app) for who in ("kiran", "ravi", "meera"))
    send(kiran, 30)

    other_bill = kiran.post("/api/bills/BILL-102/messages", json={"channel": "room", "text": "hi"})

    assert_error(other_bill, 429, "too_fast")
    assert send(ravi, 1) == send(meera, 1) == [201]


def test_limiter_forgets_people_who_have_been_quiet_for_a_minute(now):
    limiter = api._MessageLimit()
    limiter.allow("kiran")
    limiter.allow("meera")
    now[0] += 30
    limiter.allow("meera")
    now[0] += 30

    limiter.allow("ravi")

    assert sorted(limiter._attempts) == ["meera", "ravi"]


# Limit amounts


@pytest.mark.parametrize("paise", [2**53, 2**63 - 1, 2**63, 10**30])
def test_limit_above_what_a_browser_holds_exactly_is_invalid(world, seller, paise):
    assert_error(seller.put(LIMIT, json={"paise": paise}), 422, "invalid")

    assert world.services.agreements.history(SELLER) == ()


@pytest.mark.parametrize("paise", [0, 1, 2**53 - 1])
def test_limit_comes_back_as_the_same_whole_number(seller, buyer, paise):
    assert seller.put(LIMIT, json={"paise": paise}).status_code == 204

    mine = snapshot(seller)

    assert (type(mine["limit_paise"]), mine["limit_paise"]) == (int, paise)
    assert mine["history"][-1]["amount_paise"] == paise
    assert snapshot(buyer)["limit_paise"] is None


# A third company


@pytest.mark.parametrize(("method", "tail", "body"), BILL_CALLS)
def test_third_company_gets_404_on_every_bill_route(world, method, tail, body):
    offer = world.offer()
    world.services.people.add_person(Person("omar", "Omar Test", "Third Test Co", Language.EN))
    omar = world.sign_in("omar")

    there = omar.request(method, f"/api/bills/{BILL}{tail}", json=body)
    missing = omar.request(method, f"/api/bills/BILL-999{tail}", json=body)

    assert_error(there, 404, "not_found")
    assert (missing.status_code, missing.content) == (there.status_code, there.content)
    assert [bill["bill_id"] for bill in omar.get("/api/bills").json()] == ["BILL-OTHER"]
    assert world.services.rooms.messages(SELLER, Channel.ROOM) == ()
    assert world.services.agreements.current(SELLER) == offer
    assert [event.kind for event in world.services.agreements.history(SELLER)] == ["offered"]


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_offer_cannot_be_decided_through_another_bill(world, action):
    offer = world.offer()
    world.services.people.add_person(Person("omar", "Omar Test", "Third Test Co", Language.EN))
    omar = world.sign_in("omar")

    response = omar.post(f"/api/bills/BILL-OTHER/offers/{offer.id}/{action}")

    assert_error(response, 422, "invalid")
    assert world.services.agreements.current(SELLER) == offer


# What one side can see of the other


def keys_named_id(value, under=""):
    """The names of the objects that carry an "id" key, anywhere in a JSON value."""
    if isinstance(value, list):
        return {name for item in value for name in keys_named_id(item, under)}
    if not isinstance(value, dict):
        return set()
    found = {under} if "id" in value else set()
    return found.union(*(keys_named_id(item, key) for key, item in value.items()))


@pytest.mark.parametrize("hidden", [SELLER, BUYER], ids=["seller's", "buyer's"])
def test_no_response_holds_the_other_sides_private_data(world, monkeypatch, hidden):
    app = world.app(stream_seconds=0.3)
    clients = {Side.SELLER: world.sign_in("kiran", app), Side.BUYER: world.sign_in("meera", app)}
    viewer = clients[Side.BUYER if hidden.side is Side.SELLER else Side.SELLER]
    owner = clients[hidden.side]
    agent = Member(BILL, hidden.side, Role.AGENT, "hidden-agent")
    limit, refused = (4_567_891, 1_234_567) if hidden is SELLER else (765_432, 1_234_567)

    assert say(owner, f"{MARK} from the owner", "private").status_code == 201
    world.services.rooms.post(agent, Channel.PRIVATE, f"{MARK} from the agent")
    assert owner.put(LIMIT, json={"paise": limit}).status_code == 204
    over = Terms(taken_off=OUTSTANDING - Money(refused), reason=MARK)
    with pytest.raises(OverLimitError):
        world.services.agreements.offer(agent, over)
    offer = world.offer()

    responses = [
        viewer.get("/api/me"),
        say(viewer, "hello"),
        viewer.put(LIMIT, json={"paise": 100}),
        viewer.get("/api/bills"),
        viewer.get(f"/api/bills/{BILL}"),
        viewer.get(STREAM),
        decide(viewer, offer.id),
        decide(viewer, offer.id, "reject"),
        decide(viewer, offer.id, "reject"),
        decide(viewer, 999),
    ]

    assert [response.status_code for response in responses[-4:]] == [200, 200, 409, 422]
    for response in responses:
        sent = response.text + str(response.headers)
        for secret in (MARK, str(limit), str(refused), "hidden-agent"):
            assert secret not in sent
        # A 204 names a JSON content type but has no body.
        if response.content and response.headers.get("content-type") == "application/json":
            body = response.json()
            assert keys_named_id(body) <= {"offer", ""}
            assert not isinstance(body, dict) or "id" not in body or "to_pay_paise" in body
    mine = json.loads(viewer.get(f"/api/bills/{BILL}").content)
    assert [message["text"] for message in mine["room"]] == ["hello"]
    assert mine["private"] == []


def test_stream_data_carries_no_ids_or_text(world, buyer, monkeypatch):
    during_stream(
        world, monkeypatch, lambda: world.services.rooms.post(SELLER_AGENT, Channel.ROOM, MARK)
    )

    response = buyer.get(STREAM)

    assert events(response) == ['{"changed":true}']
    assert MARK not in response.text
