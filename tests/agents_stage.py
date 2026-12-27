"""The shared world of the agent tests: three bills, their rooms and scripted brains."""

from dataclasses import replace
from datetime import date

from conftest import BILL, BUYER, BUYER_CO, OUTSTANDING, SELLER, SELLER_CO, make_invoice

from remit.agents import AgentRunner, Move, MoveKind, ScriptedBrain
from remit.agreement import Agreements, Member, Role, Side, Terms
from remit.erp import StandInErp
from remit.money import Money
from remit.people import BillSides, Language, People, Person
from remit.records import BankLine, BillItem, CompanyRecords
from remit.rooms import Channel, Rooms

SECOND = "BILL-102"  # the same two companies as BILL
REVERSE = "BILL-103"  # here BILL's seller is the buyer
OTHER_CO = "Other Test Supplies"
BILLS = (BILL, SECOND, REVERSE)
LINE = BankLine("UTR-TEST-1", Money(30_000_00), date(2026, 11, 10), BUYER_CO)
BUYER_LINE = BankLine("UTR-BUYER-ONLY", Money(30_000_00), date(2026, 11, 10), SELLER_CO)
SELLER_RECORDS = CompanyRecords(
    bank=(LINE,),
    items=(BillItem("Test boxes", 10, Money(4_800_00)),),
    notes=("Ten boxes sent",),
)
BUYER_RECORDS = CompanyRecords(bank=(BUYER_LINE,), items=(), notes=("One box arrived damaged",))
# Takes money off without using a bank line.
DAMAGED = Terms(taken_off=Money(3_000_00), reason="One box arrived damaged")


def from_bank(amount, reference=LINE.reference):
    return Terms(amount, reference)


def say(text="Noted"):
    return Move(MoveKind.SAY, text)


def offer(terms, text="Here is an offer"):
    return Move(MoveKind.OFFER, text, terms)


def ask(text="Can you check this?"):
    return Move(MoveKind.ASK_PEOPLE, text)


class Spy:
    """A scripted brain that keeps every view it is shown."""

    def __init__(self, *moves):
        self._script = ScriptedBrain(moves)
        self.views = []

    def room_move(self, view):
        self.views.append(view)
        return self._script.room_move(view)


class Stage:
    """Limits start wide open: a seller takes any amount, a buyer pays up to the whole bill."""

    def __init__(self, path, clock):
        self.path, self.clock = path, clock
        self.people = People(path, clock=clock, send_code=lambda person, code: None)
        for person in (
            Person("kiran", "Kiran Test", SELLER_CO, Language.EN),
            Person("meera", "Meera Test", BUYER_CO, Language.HI),
            Person("omar", "Omar Test", OTHER_CO, Language.TE),
        ):
            self.people.add_person(person)
        self.people.add_bill(BillSides(BILL, SELLER_CO, BUYER_CO))
        self.people.add_bill(BillSides(SECOND, SELLER_CO, BUYER_CO))
        self.people.add_bill(BillSides(REVERSE, OTHER_CO, SELLER_CO))
        self.erp = StandInErp(
            clock=clock, invoices=[make_invoice(bill, OUTSTANDING) for bill in BILLS]
        )
        self.rooms = Rooms(path, clock=clock)
        self.agreements = Agreements(path, erp=self.erp, clock=clock)
        self.records = {
            SELLER_CO: SELLER_RECORDS,
            BUYER_CO: BUYER_RECORDS,
            OTHER_CO: SELLER_RECORDS,
        }
        for bill in BILLS:
            self.limit(Side.SELLER, Money(0), bill)
            self.limit(Side.BUYER, OUTSTANDING, bill)

    def runner(self, seller=None, buyer=None):
        return AgentRunner(
            agreements=self.agreements,
            rooms=self.rooms,
            people=self.people,
            records=self.records,
            erp=self.erp,
            brains={Side.SELLER: seller or Spy(), Side.BUYER: buyer or Spy()},
            clock=self.clock,
        )

    def owner(self, side, bill=BILL):
        return replace(SELLER if side is Side.SELLER else BUYER, bill_id=bill)

    def limit(self, side, amount, bill=BILL):
        self.agreements.set_limit(self.owner(side, bill), amount)

    def post(self, side, channel=Channel.ROOM, text="A person speaks", bill=BILL):
        self.rooms.post(self.owner(side, bill), channel, text)

    def room(self, bill=BILL):
        return self.rooms.messages(self.owner(Side.SELLER, bill), Channel.ROOM)

    def private(self, side, bill=BILL):
        return self.rooms.messages(self.owner(side, bill), Channel.PRIVATE)

    def agent_sides(self, bill=BILL):
        return [m.side for m in self.room(bill) if m.role is Role.AGENT]

    def offered(self, bill=BILL):
        return self.agreements.current(Member(bill, Side.SELLER, Role.OWNER, "kiran"))
