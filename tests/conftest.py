import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo

import pytest
from fastapi.testclient import TestClient

from remit.agreement import Agreements, Member, Role, Side, Terms
from remit.api import Services, create_app
from remit.erp import Contact, DocStatus, Invoice, StandInErp
from remit.money import Money
from remit.people import BillSides, Language, People, Person
from remit.razorpay import SimulatedRazorpay
from remit.rooms import Rooms
from remit.settlement import Settlement

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 13, 13, 48, tzinfo=IST)
CUSTOMER = "Acme Test Traders"
REMAINDER = Money.from_rupees_str("18000")


@dataclass
class Clock:
    now: datetime

    def __call__(self) -> datetime:
        return self.now


class NoUtcOffset(tzinfo):
    """Names a zone but gives no UTC offset, so a datetime built with it is not aware."""

    def utcoffset(self, dt: datetime | None) -> None:
        return None


def make_invoice(
    invoice_id: str, outstanding: Money, docstatus: DocStatus = DocStatus.SUBMITTED
) -> Invoice:
    return Invoice(
        id=invoice_id,
        outstanding_amount=outstanding,
        modified=NOW,
        docstatus=docstatus,
        contact=Contact(name="Asha Test", email="accounts@example.test"),
    )


def request_link(
    razorpay,
    *,
    invoice="SINV-0001",
    seq=1,
    amount=REMAINDER,
    expire_by=NOW + timedelta(hours=1),
):
    return razorpay.create_link(
        invoice=invoice,
        seq=seq,
        amount=amount,
        customer_name=CUSTOMER,
        expire_by=expire_by,
    )


def race(workers: int, attempt: Callable[[int], object]) -> list[object]:
    """Start `workers` threads at once; each result is the return value or the exception."""
    barrier = threading.Barrier(workers)
    results: list[object] = [None] * workers

    def run(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            results[index] = attempt(index)
        except Exception as exc:
            results[index] = exc

    threads = [threading.Thread(target=run, args=(index,)) for index in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not any(thread.is_alive() for thread in threads), "a racing thread hung"
    return results


@pytest.fixture
def clock() -> Clock:
    return Clock(NOW)


@pytest.fixture
def fast_thread_switching() -> Iterator[None]:
    previous = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    yield
    sys.setswitchinterval(previous)


# The web service's shared world: two signed-up owners on BILL, a third company's bill beside it.

ORIGIN = "http://testserver"
BILL = "BILL-101"
SELLER = Member(BILL, Side.SELLER, Role.OWNER, "kiran")
BUYER = Member(BILL, Side.BUYER, Role.OWNER, "meera")
SELLER_AGENT = Member(BILL, Side.SELLER, Role.AGENT, "seller-agent")
OUTSTANDING = Money(48_000_00)
TERMS = Terms(Money(30_000_00), "UTR-TEST-1", Money(3_000_00), "One box arrived damaged")
SELLER_CO = "Kiran Test Traders"
BUYER_CO = "Meera Test Stores"
MARK = "SECRET-MARK"
JSON = {"content-type": "application/json"}
BILL_CALLS = [
    ("GET", "", None),
    ("GET", "/stream", None),
    ("POST", "/messages", {"channel": "room", "text": "hello"}),
    ("PUT", "/limit", {"paise": 100}),
    ("POST", "/offers/1/approve", None),
    ("POST", "/offers/1/reject", None),
]


@dataclass
class World:
    services: Services
    erp: StandInErp  # the seller's books
    buyer_erp: StandInErp
    razorpay: SimulatedRazorpay
    codes: list[str]

    def app(self, origin=ORIGIN, stream_seconds=1.5):
        return create_app(self.services, origin=origin, stream_seconds=stream_seconds)

    def browser(self, app=None, origin=ORIGIN):
        client = TestClient(app or self.app(), base_url=origin)
        client.headers["origin"] = origin
        return client

    def sign_in(self, person_id, app=None):
        client = self.browser(app)
        invite = self.services.people.invite(person_id)
        assert client.post("/api/join", json={"invite": invite}).status_code == 204
        body = {"invite": invite, "code": self.codes[-1]}
        assert client.post("/api/join/confirm", json=body).status_code == 204
        return client

    def offer(self, terms=TERMS):
        return self.services.agreements.offer(SELLER, terms)


@pytest.fixture
def world(tmp_path, clock):
    path = tmp_path / "remit.db"
    codes: list[str] = []
    people = People(path, clock=clock, send_code=lambda person, code: codes.append(code))
    for person in (
        Person("kiran", "Kiran Test", SELLER_CO, Language.EN),
        Person("meera", "Meera Test", BUYER_CO, Language.HI),
    ):
        people.add_person(person)
    people.add_bill(BillSides(BILL, SELLER_CO, BUYER_CO))
    people.add_bill(BillSides("BILL-OTHER", "Third Test Co", "Fourth Test Co"))
    # Every bill a test lists needs books: the web layer reads what is still outstanding.
    invoices = [make_invoice(n, OUTSTANDING) for n in (BILL, "BILL-102", "BILL-OTHER")]
    erp, buyer_erp = (StandInErp(clock=clock, invoices=invoices) for _ in range(2))
    razorpay = SimulatedRazorpay(clock=clock)
    agreements = Agreements(path, erp=erp, clock=clock)
    settlement = Settlement(
        path,
        agreements=agreements,
        seller_erp=erp,
        buyer_erp=buyer_erp,
        razorpay=razorpay,
        clock=clock,
    )
    services = Services(
        people=people,
        rooms=Rooms(path, clock=clock),
        agreements=agreements,
        settlement=settlement,
    )
    return World(services, erp, buyer_erp, razorpay, codes)


@pytest.fixture
def seller(world):
    return world.sign_in("kiran")


@pytest.fixture
def buyer(world):
    return world.sign_in("meera")


def snapshot(client):
    response = client.get(f"/api/bills/{BILL}")
    assert response.status_code == 200
    return response.json()


def say(client, text, channel="room"):
    return client.post(f"/api/bills/{BILL}/messages", json={"channel": channel, "text": text})


def decide(client, offer_id, action="approve"):
    return client.post(f"/api/bills/{BILL}/offers/{offer_id}/{action}")


def assert_error(response, http_status, code, **extra):
    assert (response.status_code, response.json()) == (http_status, {"error": code, **extra})


def during_stream(world, monkeypatch, action):
    """Run `action` once, straight after the stream has taken its first reading."""
    real = world.services.rooms.visible_seq
    ran = []

    def visible_seq(member):
        seq = real(member)
        if not ran:
            ran.append(True)
            action()
        return seq

    monkeypatch.setattr(world.services.rooms, "visible_seq", visible_seq)
    return ran


def events(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return [line[5:].strip() for line in response.text.splitlines() if line.startswith("data:")]
