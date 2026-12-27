import ast
import inspect
import sqlite3
from contextlib import closing

import pytest
from conftest import NOW, make_invoice

from remit.agreement import Agreements, Member, OverLimitError, Role, Side, Terms
from remit.erp import StandInErp
from remit.errors import InvalidRequestError
from remit.money import Money
from remit.people import BillSides, Language, People, Person
from remit.rooms import Channel, Message, Rooms

BILL = "BILL-101"
SELLER = Member(BILL, Side.SELLER, Role.OWNER, "kiran")
BUYER = Member(BILL, Side.BUYER, Role.OWNER, "meera")
SELLER_2 = Member(BILL, Side.SELLER, Role.OWNER, "ravi")
SELLER_AGENT = Member(BILL, Side.SELLER, Role.AGENT, "seller-agent")
OTHER_SELLER = Member("BILL-102", Side.SELLER, Role.OWNER, "kiran")
OTHER_BUYER = Member("BILL-102", Side.BUYER, Role.OWNER, "meera")


@pytest.fixture
def path(tmp_path):
    return tmp_path / "rooms.db"


@pytest.fixture
def rooms(path, clock):
    return Rooms(path, clock=clock)


def erp_for(clock):
    return StandInErp(clock=clock, invoices=[make_invoice(BILL, Money(48_000_00))])


def texts(rooms, member, channel):
    return [message.text for message in rooms.messages(member, channel)]


def test_both_sides_read_the_room(rooms):
    first = rooms.post(SELLER, Channel.ROOM, "Hello")
    second = rooms.post(BUYER, Channel.ROOM, "One box was damaged")
    assert first == Message(
        first.id, BILL, Channel.ROOM, Side.SELLER, Role.OWNER, "kiran", "Hello", NOW
    )
    assert second.id > first.id
    for member in (SELLER, BUYER):
        assert rooms.messages(member, Channel.ROOM) == (first, second)
        assert rooms.messages(member, Channel.PRIVATE) == ()


def test_private_message_is_seen_by_one_side_only(rooms):
    mine = rooms.post(SELLER, Channel.PRIVATE, "I can accept less")
    theirs = rooms.post(BUYER, Channel.PRIVATE, "I can pay more")
    agent = rooms.post(SELLER_AGENT, Channel.PRIVATE, "Noted")
    assert agent.role is Role.AGENT
    for member in (SELLER, SELLER_2, SELLER_AGENT):
        assert rooms.messages(member, Channel.PRIVATE) == (mine, agent)
    assert rooms.messages(BUYER, Channel.PRIVATE) == (theirs,)
    assert rooms.messages(BUYER, Channel.ROOM) == ()


def test_visible_seq_is_zero_when_nothing_is_visible(rooms):
    assert rooms.visible_seq(SELLER) == 0
    rooms.post(SELLER, Channel.PRIVATE, "Only mine")
    assert rooms.visible_seq(BUYER) == 0


def test_visible_seq_ignores_the_other_sides_private_message(rooms):
    rooms.post(SELLER, Channel.ROOM, "Hello")
    buyer_before, seller_before = rooms.visible_seq(BUYER), rooms.visible_seq(SELLER)
    assert buyer_before > 0
    rooms.post(SELLER, Channel.PRIVATE, "Only mine")
    assert rooms.visible_seq(BUYER) == buyer_before
    assert rooms.visible_seq(SELLER) > seller_before


def test_another_bills_messages_are_not_returned(rooms):
    rooms.post(OTHER_SELLER, Channel.ROOM, "Other bill")
    rooms.post(OTHER_SELLER, Channel.PRIVATE, "Other bill, private")
    for member in (SELLER, BUYER):
        assert rooms.messages(member, Channel.ROOM) == ()
        assert rooms.messages(member, Channel.PRIVATE) == ()
        assert rooms.visible_seq(member) == 0
    assert texts(rooms, OTHER_BUYER, Channel.ROOM) == ["Other bill"]


@pytest.mark.parametrize("channel", list(Channel))
@pytest.mark.parametrize("text", ["", "  \n", "\t\r\n ", "a" * 2001, f" {'a' * 2001} ", "a" * 5000])
def test_blank_and_too_long_text_is_refused(rooms, channel, text):
    with pytest.raises(InvalidRequestError):
        rooms.post(SELLER, channel, text)
    assert rooms.messages(SELLER, channel) == ()
    assert rooms.visible_seq(SELLER) == 0


@pytest.mark.parametrize("channel", ["public", "room", None, 1])
def test_channel_that_is_not_a_channel_is_refused(rooms, channel):
    with pytest.raises(InvalidRequestError):
        rooms.post(SELLER, channel, "Hello")
    assert rooms.visible_seq(SELLER) == rooms.visible_seq(BUYER) == 0


@pytest.mark.parametrize("text", [None, 5, b"Hello", ["Hello"], "\ud800", "Hello \ud800"])
def test_text_that_is_not_a_storable_string_is_refused(rooms, text):
    with pytest.raises(InvalidRequestError):
        rooms.post(SELLER, Channel.ROOM, text)
    assert rooms.messages(SELLER, Channel.ROOM) == ()


@pytest.mark.parametrize("text", ["a", "a" * 2000, "త" * 2000])
def test_text_is_trimmed_before_the_length_is_checked(rooms, text):
    assert rooms.post(SELLER, Channel.ROOM, f" \n\t{text} \r\n").text == text
    assert texts(rooms, BUYER, Channel.ROOM) == [text]


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert('x')</script> &amp; <b>bold</b>",
        "ఒక పెట్టె పాడైంది",
        "first line\n\n  second line",
        "'; DROP TABLE messages; --",
    ],
)
def test_html_and_telugu_text_is_kept_exactly(rooms, text):
    assert rooms.post(SELLER, Channel.ROOM, text).text == text
    assert texts(rooms, BUYER, Channel.ROOM) == [text]


@pytest.mark.parametrize(
    "text",
    [
        "\u200b",  # zero width space
        "\u200c\u200d",  # zero width non-joiner and joiner
        "\ufeff\u2060\u00ad",  # byte order mark, word joiner, soft hyphen
        "\u202e",  # right-to-left override
        "\x00\x07\x1b\x7f",  # control characters
        "\u00a0\u3000\u2028\u2029",  # spaces and separators
        " \u200b \n \u200b ",
    ],
    ids=ascii,
)
def test_text_with_nothing_to_see_is_refused(rooms, text):
    with pytest.raises(InvalidRequestError):
        rooms.post(SELLER, Channel.ROOM, text)
    assert rooms.messages(SELLER, Channel.ROOM) == ()


@pytest.mark.parametrize(
    "text",
    ["సాఫ్ట్\u200cవేర్ బిల్లు", "క్\u200dష", "क्\u200dष और क्\u200cष"],
    ids=["telugu non-joiner", "telugu joiner", "hindi both"],
)
def test_joiners_inside_telugu_and_hindi_text_are_kept_exactly(rooms, text):
    assert rooms.post(SELLER, Channel.ROOM, text).text == text
    assert texts(rooms, BUYER, Channel.ROOM) == [text]


def test_messages_cannot_be_edited_or_deleted(rooms, path):
    posted = rooms.post(SELLER, Channel.ROOM, "Hello")
    with closing(sqlite3.connect(path)) as db:
        tables = [
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        assert tables
        for table in tables:
            column = db.execute(f"PRAGMA table_info({table})").fetchone()[1]
            for statement in (f"UPDATE {table} SET {column} = {column}", f"DELETE FROM {table}"):
                with pytest.raises(sqlite3.IntegrityError):
                    db.execute(statement)
    assert rooms.messages(SELLER, Channel.ROOM) == (posted,)


def test_messages_survive_reopening_the_file(rooms, path, clock):
    room = rooms.post(SELLER, Channel.ROOM, "Hello")
    private = rooms.post(SELLER, Channel.PRIVATE, "Only mine")
    seq = rooms.visible_seq(SELLER)
    again = Rooms(path, clock=clock)
    assert again.messages(SELLER, Channel.ROOM) == (room,)
    assert again.messages(SELLER, Channel.PRIVATE) == (private,)
    assert again.visible_seq(SELLER) == seq
    assert again.post(BUYER, Channel.ROOM, "Hi").id > private.id


def test_people_rooms_and_agreements_share_one_file(path, clock):
    def build():
        return (
            People(path, clock=clock, send_code=lambda person, code: None),
            Rooms(path, clock=clock),
            Agreements(path, erp=erp_for(clock), clock=clock),
        )

    people, rooms, deals = build()
    sides = BillSides(BILL, seller="Asha Test Mills", buyer="Acme Test Traders")
    people.add_bill(sides)
    people.add_person(Person("kiran", "Kiran Test", "Asha Test Mills", Language.EN))
    posted = rooms.post(SELLER, Channel.ROOM, "Hello")
    offer = deals.offer(SELLER, Terms())

    people, rooms, deals = build()
    assert people.bill(BILL) == sides
    assert rooms.messages(BUYER, Channel.ROOM) == (posted,)
    assert deals.current(BUYER) == offer


def test_rooms_does_not_import_agreements():
    tree = ast.parse(inspect.getsource(inspect.getmodule(Rooms)))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    assert not imported & {"Agreements", "agreement", "remit.agreement", "*"}


def test_agreement_visible_seq_ignores_the_other_sides_refusal(path, clock):
    deals = Agreements(path, erp=erp_for(clock), clock=clock)
    assert deals.visible_seq(SELLER) == deals.visible_seq(BUYER) == 0
    deals.offer(BUYER, Terms())
    assert deals.visible_seq(SELLER) == deals.visible_seq(BUYER) == 1
    with pytest.raises(OverLimitError):
        deals.offer(SELLER_AGENT, Terms())
    assert deals.visible_seq(SELLER) == 2
    assert deals.visible_seq(BUYER) == 1
