"""The 64 KiB cap on request bodies, and the no-store header on every kind of answer."""

import pytest
from conftest import BILL, JSON, ORIGIN, SELLER, assert_error, decide, events, say
from fastapi.testclient import TestClient

from remit.agreement import Side
from remit.rooms import Channel

LARGEST = 65_536
MESSAGES = f"/api/bills/{BILL}/messages"
MESSAGE = b'{"channel": "room", "text": "hi"}'
BODYLESS = ["approve", "reject", "leave"]


def sized(size, payload=b""):
    return payload.ljust(size)


def chunked(body, taken=None):
    """Sent without a Content-Length; `taken` gets each chunk the server side pulls."""
    for part in (body[:1000], body[1000:]):
        if taken is not None:
            taken.append(part)
        yield part


def send_bodyless(client, action, offer_id, content):
    path = "/api/leave" if action == "leave" else f"/api/bills/{BILL}/offers/{offer_id}/{action}"
    return client.post(path, content=content)


def record(world):
    deals = world.services.agreements
    return deals.current(SELLER), deals.history(SELLER)


# A declared length


@pytest.mark.parametrize(("size", "status", "saved"), [(LARGEST, 201, 1), (LARGEST + 1, 413, 0)])
def test_message_body_is_accepted_up_to_64_kib(world, seller, size, status, saved):
    response = seller.post(MESSAGES, content=sized(size, MESSAGE), headers=JSON)

    assert response.status_code == status
    assert len(world.services.rooms.messages(SELLER, Channel.ROOM)) == saved


@pytest.mark.parametrize("path", [MESSAGES, f"/api/bills/{BILL}/offers/1/approve", "/api/leave"])
def test_without_a_session_only_a_body_within_the_cap_gets_as_far_as_401(world, path):
    client = world.browser()

    within = client.post(path, content=sized(LARGEST, MESSAGE), headers=JSON)
    over = client.post(path, content=sized(LARGEST + 1, MESSAGE), headers=JSON)

    assert_error(within, 401, "no_session")
    assert_error(over, 413, "too_large")


@pytest.mark.parametrize("action", BODYLESS)
def test_oversized_bodyless_call_does_nothing(world, seller, action):
    offer = world.offer()

    response = send_bodyless(seller, action, offer.id, sized(LARGEST + 1))

    assert_error(response, 413, "too_large")
    assert "set-cookie" not in response.headers
    assert world.services.agreements.current(SELLER) == offer
    assert seller.get("/api/me").status_code == 200


@pytest.mark.parametrize("action", BODYLESS)
def test_bodyless_call_with_the_largest_body_still_works(world, seller, action):
    offer = world.offer()

    response = send_bodyless(seller, action, offer.id, sized(LARGEST))

    assert response.status_code == (204 if action == "leave" else 200)


# No declared length


@pytest.mark.parametrize(("size", "status", "saved"), [(LARGEST, 201, 1), (LARGEST + 1, 413, 0)])
def test_chunked_message_body_is_accepted_up_to_64_kib(world, seller, size, status, saved):
    taken = []

    response = seller.post(MESSAGES, content=chunked(sized(size, MESSAGE), taken), headers=JSON)

    assert "content-length" not in response.request.headers
    assert len(taken) == 2  # a route that reads its body does pull the chunks
    assert response.status_code == status
    assert len(world.services.rooms.messages(SELLER, Channel.ROOM)) == saved
    if status == 413:
        assert_error(response, 413, "too_large")


@pytest.mark.parametrize("path", ["/api/join", MESSAGES])
def test_chunked_oversized_body_without_a_session_is_too_large(world, path):
    body = chunked(sized(LARGEST + 1, b'{"invite": "x"}'))

    response = world.browser().post(path, content=body, headers=JSON)

    assert_error(response, 413, "too_large")
    assert world.codes == []


# A route that reads no body never pulls a chunked one, so its size cannot matter.


@pytest.mark.parametrize("oversized", [False, True], ids=["empty", "oversized chunked"])
@pytest.mark.parametrize(
    ("action", "status", "offer_status", "approved_by", "kinds", "signed_in"),
    [
        ("approve", 200, "open", {Side.SELLER}, ["offered", "approved"], True),
        ("reject", 200, "rejected", set(), ["offered", "rejected"], True),
        ("leave", 204, "open", set(), ["offered"], False),
    ],
)
def test_bodyless_call_has_the_same_result_whatever_body_it_carries(
    world, seller, oversized, action, status, offer_status, approved_by, kinds, signed_in
):
    offer = world.offer()
    session = seller.cookies["remit_session"]
    taken = []
    content = chunked(sized(LARGEST + 1), taken) if oversized else b""

    response = send_bodyless(seller, action, offer.id, content)

    assert response.status_code == status
    if oversized:
        assert "content-length" not in response.request.headers
    current, history = record(world)
    assert current.id == offer.id
    assert (current.status, current.approved_by) == (offer_status, approved_by)
    assert [event.kind for event in history] == kinds
    assert {event.actor_id for event in history} == {"kiran"}
    assert (world.services.people.person(session) is not None) is signed_in
    assert taken == []


@pytest.mark.parametrize(
    ("with_session", "origin", "status", "code"),
    [
        (False, ORIGIN, 401, "no_session"),
        (True, "https://evil.example", 403, "wrong_origin"),
        (True, None, 403, "wrong_origin"),
    ],
    ids=["no session", "wrong origin", "no origin"],
)
@pytest.mark.parametrize("action", BODYLESS)
def test_refused_bodyless_call_with_a_chunked_body_changes_nothing(
    world, seller, action, with_session, origin, status, code
):
    offer = world.offer()
    before = record(world)
    session = seller.cookies["remit_session"]
    client = seller if with_session else world.browser()
    if origin is None:
        del client.headers["origin"]
    else:
        client.headers["origin"] = origin
    taken = []

    response = send_bodyless(client, action, offer.id, chunked(sized(LARGEST + 1), taken))

    assert "content-length" not in response.request.headers
    assert_error(response, status, code)
    assert record(world) == before
    assert world.services.people.person(session) is not None
    assert taken == []


# No caching


def assert_uncached(response, status):
    assert response.status_code == status
    assert response.headers.get_list("cache-control") == ["no-store"]


def test_no_answer_may_be_cached(world, seller):
    assert_uncached(seller.get("/api/me"), 200)
    assert_uncached(say(seller, "hi"), 201)
    assert_uncached(seller.put("/api/me/language", json={"language": "te"}), 204)
    assert_uncached(world.browser().get("/api/me"), 401)
    assert_uncached(seller.get("/api/bills/BILL-OTHER"), 404)
    assert_uncached(seller.get("/api/nope"), 404)
    assert_uncached(say(seller, " "), 422)
    assert_uncached(decide(seller, 999), 422)
    assert_uncached(seller.post(MESSAGES, content=sized(LARGEST + 1)), 413)
    assert_uncached(seller.post(MESSAGES, content=chunked(sized(LARGEST + 1)), headers=JSON), 413)


def test_server_error_may_not_be_cached(world, monkeypatch):
    app = world.app()
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set("remit_session", world.sign_in("kiran", app).cookies["remit_session"])

    def fail(member):
        raise RuntimeError

    monkeypatch.setattr(world.services.agreements, "current", fail)

    assert_uncached(client.get(f"/api/bills/{BILL}"), 500)


def test_stream_may_not_be_cached(world):
    buyer = world.sign_in("meera", world.app(stream_seconds=0.1))

    response = buyer.get(f"/api/bills/{BILL}/stream")

    assert events(response) == []
    assert_uncached(response, 200)
