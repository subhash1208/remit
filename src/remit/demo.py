"""The demo: made-up companies, scripted agents, simulated payment and two pages of its own."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from re import sub

from fastapi import FastAPI, Response
from fastapi.responses import HTMLResponse
from starlette.exceptions import HTTPException

from remit.agents import AgentRunner, Move, MoveKind, ScriptedBrain
from remit.agreement import Agreements, Member, Role, Side, Terms
from remit.api import Services, create_app
from remit.erp import Contact, DocStatus, Invoice, StandInErp
from remit.errors import InvalidRequestError
from remit.money import Money
from remit.people import BillSides, Language, People, Person
from remit.razorpay import LinkStatus, PaymentLink, SimulatedRazorpay
from remit.records import BankLine, CompanyRecords
from remit.rooms import Rooms
from remit.settlement import Settlement

_SELLER = "Kiran Traders"
_BUYER = "Anand Stores"
_PEOPLE = (
    Person("kiran", "Kiran", _SELLER, Language.EN),
    Person("meera", "Meera", _BUYER, Language.EN),
)
_BILLS = (
    (BillSides("101", _SELLER, _BUYER, "damaged_goods"), Money(48_000_00)),
    (BillSides("102", _SELLER, "Patel Foods", "checking_delivery"), Money(42_000_00)),
    (BillSides("103", _SELLER, "City Mart", "needs_tax_certificate"), Money(32_500_00)),
    (BillSides("104", _SELLER, "Joshi & Sons", "promised_friday"), Money(12_000_00)),
)
_SCRIPTED_BILL = "101"  # a script is one room's talk
_LOWEST = Money(14_000_00)  # the least Kiran takes for it
_PAID_EARLIER = Money(30_000_00)
_BANK_REFERENCE = "UTR-DEMO-0001"

# At one turn a second, time to read the last line.
_PAUSE = (Move(MoveKind.WAIT),) * 3
_SELLER_MOVES = (
    Move(MoveKind.SAY, "Bill 101 still shows ₹48,000 unpaid. What is holding it up?"),
    *_PAUSE,
    # Below Kiran's limit, so the server refuses it.
    Move(
        MoveKind.OFFER,
        "I can take ₹6,000 off.",
        Terms(_PAID_EARLIER, _BANK_REFERENCE, Money(6_000_00), "Damaged goods"),
    ),
    *_PAUSE,
    Move(
        MoveKind.OFFER,
        "I found your ₹30,000 payment. With ₹3,000 off for the damaged box, "
        "₹15,000 is left to pay.",
        Terms(_PAID_EARLIER, _BANK_REFERENCE, Money(3_000_00), "One box arrived damaged"),
    ),
)
_BUYER_MOVES = (
    *_PAUSE,
    Move(
        MoveKind.SAY,
        f"We paid ₹30,000 earlier, bank reference {_BANK_REFERENCE}. "
        "Also, one box arrived damaged.",
    ),
    *_PAUSE,
    Move(MoveKind.SAY, "That is fair. We will pay once both owners approve."),
)

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Settings:
    """Where the demo listens and the address browsers use for it."""

    host: str
    port: int
    origin: str


def settings_from(environ: Mapping[str, str]) -> Settings:
    """Read REMIT_HOST, PORT and REMIT_ORIGIN; ValueError for a bad port."""
    # `or`, so that an empty REMIT_HOST does not listen on every interface.
    host = environ.get("REMIT_HOST") or "127.0.0.1"
    text = environ.get("PORT") or "8000"
    if not (text.isdecimal() and 0 < int(text) <= 65535):
        raise ValueError(f"PORT must be a number from 1 to 65535, not {text!r}")
    port = int(text)
    address = f"[{host}]" if ":" in host else host
    default = f"http://{address}" if port == 80 else f"http://{address}:{port}"
    origin = environ.get("REMIT_ORIGIN") or default
    # Browsers send an origin without a closing slash, and without port 80.
    return Settings(host, port, origin.rstrip("/"))


@dataclass(eq=False)
class Demo:
    """The made-up world, the app that serves it and the thread that moves it on."""

    app: FastAPI
    links: dict[str, str]  # one join link per person id
    services: Services
    seller_erp: StandInErp
    buyer_erp: StandInErp
    razorpay: SimulatedRazorpay
    runner: AgentRunner
    tick_seconds: float

    def __post_init__(self) -> None:
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def step(self) -> None:
        """Settle what is due on every bill and give the scripted agents one turn."""
        for sides, _ in _BILLS:
            try:
                self.services.settlement.advance(sides.bill_id, sides.buyer)
                if sides.bill_id == _SCRIPTED_BILL:
                    self.runner.step(sides.bill_id)
            except Exception as exc:  # one bad bill must not stop the others
                # The type only: an error's text could hold a name or a message.
                _log.warning("bill %s: step failed: %s", sides.bill_id, type(exc).__name__)

    def start(self) -> None:
        """Step in the background until `stop`."""
        self._thread.start()

    def stop(self) -> None:
        """End the background thread and wait for it."""
        self._stopped.set()
        if self._thread.is_alive():
            self._thread.join()

    def _run(self) -> None:
        while not self._stopped.wait(self.tick_seconds):
            self.step()


def build_demo(
    folder: Path, *, origin: str, clock: Callable[[], datetime], tick_seconds: float = 1.0
) -> Demo:
    """Seed the made-up companies in the empty `folder` and build the app that serves them."""
    path = folder / "remit.db"
    codes: deque[tuple[str, str]] = deque(maxlen=20)  # (name, code), newest first
    people = People(
        path, clock=clock, send_code=lambda person, code: codes.appendleft((person.name, code))
    )
    for person in _PEOPLE:
        people.add_person(person)
    for sides, _ in _BILLS:
        people.add_bill(sides)
    now = clock()
    contact = Contact("Accounts Desk", "accounts@example.test")
    invoices = [
        Invoice(sides.bill_id, amount, now, DocStatus.SUBMITTED, contact)
        for sides, amount in _BILLS
    ]
    seller_erp, buyer_erp = (StandInErp(clock=clock, invoices=invoices) for _ in range(2))
    razorpay = SimulatedRazorpay(clock=clock)
    agreements = Agreements(path, erp=seller_erp, clock=clock)
    agreements.set_limit(Member(_SCRIPTED_BILL, Side.SELLER, Role.OWNER, "kiran"), _LOWEST)
    rooms = Rooms(path, clock=clock)
    settlement = Settlement(
        path,
        agreements=agreements,
        seller_erp=seller_erp,
        buyer_erp=buyer_erp,
        razorpay=razorpay,
        clock=clock,
    )
    services = Services(people=people, rooms=rooms, agreements=agreements, settlement=settlement)
    paid_on = now.date() - timedelta(days=22)
    line = BankLine(_BANK_REFERENCE, _PAID_EARLIER, paid_on, _BUYER)
    runner = AgentRunner(
        agreements=agreements,
        rooms=rooms,
        people=people,
        records={_SELLER: CompanyRecords(bank=(line,), items=(), notes=())},
        erp=seller_erp,
        brains={
            Side.SELLER: ScriptedBrain(_SELLER_MOVES),
            Side.BUYER: ScriptedBrain(_BUYER_MOVES),
        },
        clock=clock,
    )
    app = create_app(services, origin=origin)
    _add_demo_pages(app, razorpay, codes)
    links = {person.id: f"{origin}/join#{people.invite(person.id)}" for person in _PEOPLE}
    return Demo(app, links, services, seller_erp, buyer_erp, razorpay, runner, tick_seconds)


def _add_demo_pages(
    app: FastAPI, razorpay: SimulatedRazorpay, codes: deque[tuple[str, str]]
) -> None:
    """The inbox of one-time codes and the stand-in payment page."""

    def find(link_id: str) -> PaymentLink:
        try:
            return razorpay.fetch(link_id)
        except InvalidRequestError:
            raise HTTPException(404) from None

    @app.get("/demo/inbox")
    def inbox() -> HTMLResponse:
        rows = "".join(
            f'<div class="row"><span>{escape(name)}</span><strong>{escape(code)}</strong></div>'
            for name, code in tuple(codes)
        )
        return _page("Demo inbox", rows or "<p>No codes yet.</p>")

    @app.get("/demo/pay/{link_id}")
    def pay_page(link_id: str) -> HTMLResponse:
        link = find(link_id)
        amount = _rupees(link.amount)
        if link.status is LinkStatus.CREATED:
            action = (
                f'<button type="button" class="go">Pay {amount}</button>'
                '<p class="notice" role="alert" hidden>That did not go through. Try again.</p>'
            )
        elif link.status is LinkStatus.PAID:
            action = "<p>This is paid.</p>"
        else:
            action = "<p>This link is no longer open.</p>"
        return _page(
            "Demo: no real money",
            f'<div class="row"><span>Bill {escape(link.invoice)}</span>'
            f'<strong>{amount}</strong></div>{action}<a href="/">Back to the room</a>',
            '<script type="module" src="/web/pay.js"></script>',
        )

    @app.post("/demo/pay/{link_id}")
    def pay(link_id: str) -> Response:
        link = find(link_id)
        try:
            razorpay.simulate_customer_payment(link.id, link.amount)
        except InvalidRequestError:  # already paid, or expired
            return Response(status_code=409)
        return Response(status_code=204)


def _rupees(amount: Money) -> str:
    """The amount as the app shows it: Indian grouping, paise only when there are some."""
    rupees, paise = divmod(amount.paise, 100)
    grouped = sub(r"(?<=\d)(?=(\d\d)*\d{3}$)", ",", str(rupees))
    return f"₹{grouped}.{paise:02d}" if paise else f"₹{grouped}"


def _page(title: str, body: str, head: str = "") -> HTMLResponse:
    """A demo page; every value put into the arguments must already be escaped."""
    return HTMLResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{title}</title><link rel="icon" href="/web/icon.svg" type="image/svg+xml">'
        f'<link rel="stylesheet" href="/web/app.css">{head}</head>'
        f'<body><main class="landing"><h1>{title}</h1><div class="sheet">{body}</div></main>'
        "</body></html>"
    )
