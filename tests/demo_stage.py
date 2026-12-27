"""A demo built in a test folder, signed-in browsers for it and ways to move it on."""

import re
import time

from conftest import ORIGIN
from fastapi.testclient import TestClient

from remit.agreement import Member, Role, Side
from remit.demo import build_demo
from remit.rooms import Channel

BILL = "101"
TO_PAY = 15_000_00
SELLER_101 = Member(BILL, Side.SELLER, Role.OWNER, "kiran")
_CODE = re.compile(r"(?<![0-9A-Za-z#])\d{6}(?![0-9A-Za-z])")


def new_demo(folder, clock, **options):
    folder.mkdir(exist_ok=True)
    return build_demo(folder, origin=ORIGIN, clock=clock, **options)


def browser(demo):
    client = TestClient(demo.app, base_url=ORIGIN)
    client.headers["origin"] = ORIGIN
    return client


def inbox_codes(client):
    """The codes on the demo's inbox page, newest first."""
    response = client.get("/demo/inbox")
    assert response.status_code == 200
    return _CODE.findall(response.text)


def invite_of(demo, person):
    return demo.links[person].split("#", 1)[1]


def sign_in(demo, person):
    client = browser(demo)
    invite = invite_of(demo, person)
    assert client.post("/api/join", json={"invite": invite}).status_code == 204
    body = {"invite": invite, "code": inbox_codes(client)[0]}
    assert client.post("/api/join/confirm", json=body).status_code == 204
    return client


def get(client, bill=BILL):
    response = client.get(f"/api/bills/{bill}")
    assert response.status_code == 200
    return response.json()


def bill_ids(demo):
    return [sides.bill_id for sides in demo.services.people.bills_of("Kiran Traders")]


def room(demo, bill=BILL):
    member = Member(bill, Side.SELLER, Role.OWNER, "kiran")
    return demo.services.rooms.messages(member, Channel.ROOM)


def offer(demo):
    return demo.services.agreements.current(SELLER_101)


def step_until(demo, done, most=30):
    for _ in range(most):
        if done():
            return
        demo.step()
    assert done(), f"not reached in {most} steps"


def approve_both(demo, seller, buyer):
    step_until(demo, lambda: offer(demo) is not None)
    for client in (seller, buyer):
        path = f"/api/bills/{BILL}/offers/{offer(demo).id}/approve"
        assert client.post(path).status_code == 200


def issue_link(demo):
    """Both owners agree and the background step makes the link; returns the buyer and its path."""
    seller, buyer = sign_in(demo, "kiran"), sign_in(demo, "meera")
    approve_both(demo, seller, buyer)
    step_until(demo, lambda: get(buyer)["settlement"]["pay_url"] is not None)
    return buyer, get(buyer)["settlement"]["pay_url"]


def wait_for(done, what, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found := done():
            return found
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")
