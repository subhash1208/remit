import hmac
import secrets
from dataclasses import FrozenInstanceError
from datetime import timedelta

import pytest
from conftest import race

from remit.agreement import Member, Role, Side
from remit.errors import InvalidRequestError
from remit.people import BillSides, JoinError, Language, People, Person

MESSAGE = "This link or code did not work. Ask for a new one."
KIRAN = Person("kiran", "Kiran Test", "Asha Test Mills", Language.EN)
RAVI = Person("ravi", "Ravi Test", "Asha Test Mills", Language.TE)
MEERA = Person("meera", "Meera Test", "Acme Test Traders", Language.HI)
OMAR = Person("omar", "Omar Test", "Other Test Stores", Language.EN)
BILL = BillSides("BILL-101", seller="Asha Test Mills", buyer="Acme Test Traders")
REVERSED = BillSides("BILL-102", seller="Acme Test Traders", buyer="Asha Test Mills")
UNRELATED = BillSides("BILL-103", seller="Other Test Stores", buyer="Fourth Test Depot")
TICK = timedelta(microseconds=1)
CODE_LIFE = timedelta(minutes=10)
INVITE_LIFE = timedelta(days=30)
SESSION_LIFE = timedelta(days=7)
HOUR = timedelta(hours=1)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "rooms.db"


@pytest.fixture
def sent():
    return []


@pytest.fixture
def open_people(path, clock, sent):
    def build():
        return People(path, clock=clock, send_code=lambda person, code: sent.append((person, code)))

    return build


@pytest.fixture
def people(open_people):
    built = open_people()
    for person in (KIRAN, RAVI, MEERA, OMAR):
        built.add_person(person)
    for sides in (BILL, REVERSED, UNRELATED):
        built.add_bill(sides)
    return built


def new_code(people, sent, invite):
    people.request_code(invite)
    return sent[-1][1]


def join(people, sent, person=KIRAN):
    invite = people.invite(person.id)
    return people.confirm(invite, new_code(people, sent, invite))


def wrong(code):
    return f"{(int(code) + 1) % 1_000_000:06d}"


def refused(call, *args):
    with pytest.raises(JoinError) as caught:
        call(*args)
    assert str(caught.value) == MESSAGE


def guess_wrong(people, invite, code, times):
    for _ in range(times):
        refused(people.confirm, invite, wrong(code))


def test_link_and_code_open_a_session(people, sent):
    invite = people.invite(KIRAN.id)
    people.request_code(invite)
    [(person, code)] = sent
    assert person == KIRAN
    assert len(code) == 6
    assert code.isdigit()
    session = people.confirm(invite, code)
    assert people.person(session) == KIRAN
    assert len(invite) == len(session) == 43
    assert invite != session
    assert people.person(invite) is None


def test_codes_keep_leading_zeros(people, sent, monkeypatch):
    monkeypatch.setattr(secrets, "randbelow", lambda _: 7)
    invite = people.invite(KIRAN.id)
    assert new_code(people, sent, invite) == "000007"
    refused(people.confirm, invite, "7")
    assert people.person(people.confirm(invite, "000007")) == KIRAN


def test_wrong_code_is_refused(people, sent):
    invite = people.invite(KIRAN.id)
    guess_wrong(people, invite, new_code(people, sent, invite), 1)


@pytest.mark.parametrize("guess", ["", "      ", "12345", "1234567", "abcdef", "\u0966" * 6])
def test_malformed_code_is_refused(people, sent, guess):
    invite = people.invite(KIRAN.id)
    new_code(people, sent, invite)
    refused(people.confirm, invite, guess)


@pytest.mark.parametrize("invite", ["", "unknown-invite", "ఆహ్వానం"])
def test_unknown_invite_is_refused(people, sent, invite):
    refused(people.request_code, invite)
    refused(people.confirm, invite, "000000")
    assert sent == []


def test_confirm_without_a_code_is_refused(people):
    refused(people.confirm, people.invite(KIRAN.id), "000000")


def test_a_code_only_works_with_its_own_link(people, sent, monkeypatch):
    codes = iter([111111, 222222])
    monkeypatch.setattr(secrets, "randbelow", lambda _: next(codes))
    mine, theirs = people.invite(KIRAN.id), people.invite(MEERA.id)
    my_code = new_code(people, sent, mine)
    new_code(people, sent, theirs)
    refused(people.confirm, theirs, my_code)


def test_right_code_still_works_after_four_wrong_tries(people, sent):
    invite = people.invite(KIRAN.id)
    code = new_code(people, sent, invite)
    guess_wrong(people, invite, code, 4)
    assert people.person(people.confirm(invite, code)) == KIRAN


def test_sixth_try_fails_even_with_the_right_code(people, sent):
    invite = people.invite(KIRAN.id)
    code = new_code(people, sent, invite)
    guess_wrong(people, invite, code, 5)
    refused(people.confirm, invite, code)
    # A locked code does not lock the link.
    assert people.confirm(invite, new_code(people, sent, invite))


def test_code_works_once(people, sent):
    invite = people.invite(KIRAN.id)
    code = new_code(people, sent, invite)
    people.confirm(invite, code)
    refused(people.confirm, invite, code)


def test_code_expires_at_ten_minutes(people, sent, clock):
    invite = people.invite(KIRAN.id)
    code = new_code(people, sent, invite)
    clock.now += CODE_LIFE
    refused(people.confirm, invite, code)


def test_code_works_just_before_ten_minutes(people, sent, clock):
    invite = people.invite(KIRAN.id)
    code = new_code(people, sent, invite)
    clock.now += CODE_LIFE - TICK
    assert people.confirm(invite, code)


def test_new_code_cancels_the_old_one(people, sent, monkeypatch):
    codes = iter([111111, 222222])
    monkeypatch.setattr(secrets, "randbelow", lambda _: next(codes))
    invite = people.invite(KIRAN.id)
    old = new_code(people, sent, invite)
    new = new_code(people, sent, invite)
    refused(people.confirm, invite, old)
    assert people.confirm(invite, new)


def test_sixth_code_in_an_hour_is_refused(people, sent):
    invite = people.invite(KIRAN.id)
    codes = [new_code(people, sent, invite) for _ in range(5)]
    refused(people.request_code, invite)
    assert len(sent) == 5
    # The refused request made no code, so the fifth is still live.
    assert people.confirm(invite, codes[-1])
    assert new_code(people, sent, people.invite(KIRAN.id))


def test_code_limit_is_a_sliding_hour(people, sent, clock):
    invite = people.invite(KIRAN.id)
    start = clock.now
    for index in range(5):
        clock.now = start + index * timedelta(minutes=10)
        people.request_code(invite)
    clock.now = start + HOUR - TICK
    refused(people.request_code, invite)
    clock.now = start + HOUR
    people.request_code(invite)
    refused(people.request_code, invite)
    assert len(sent) == 6


def test_same_link_works_again_with_a_new_code(people, sent, clock):
    invite = people.invite(KIRAN.id)
    first = people.confirm(invite, new_code(people, sent, invite))
    clock.now += timedelta(days=3)
    second = people.confirm(invite, new_code(people, sent, invite))
    assert second != first
    assert people.person(first) == people.person(second) == KIRAN


def test_invite_expires_at_thirty_days(people, sent, clock):
    invite = people.invite(KIRAN.id)
    clock.now += INVITE_LIFE - TICK
    code = new_code(people, sent, invite)
    clock.now += TICK
    refused(people.confirm, invite, code)
    refused(people.request_code, invite)
    assert len(sent) == 1


def test_session_expires_at_seven_days(people, sent, clock):
    session = join(people, sent)
    clock.now += SESSION_LIFE - TICK
    assert people.person(session) == KIRAN
    clock.now += TICK
    assert people.person(session) is None


def test_ended_session_is_refused(people, sent):
    ended, kept = join(people, sent), join(people, sent)
    people.end_session(ended)
    assert people.person(ended) is None
    assert people.person(kept) == KIRAN


@pytest.mark.parametrize("session", ["", "unknown-session", "సెషన్"])
def test_unknown_session_is_no_person(people, session):
    assert people.person(session) is None


def test_ending_an_unknown_session_does_nothing(people, sent):
    session = join(people, sent)
    people.end_session("unknown-session")
    assert people.person(session) == KIRAN


@pytest.mark.parametrize("call", ["invite", "set_language"])
def test_unknown_person_is_refused(people, call):
    args = ("nobody", Language.HI) if call == "set_language" else ("nobody",)
    with pytest.raises(InvalidRequestError):
        getattr(people, call)(*args)


def test_duplicate_person_is_refused(people, sent):
    with pytest.raises(InvalidRequestError):
        people.add_person(Person(KIRAN.id, "Changed Test", OMAR.company, Language.HI))
    assert people.person(join(people, sent)) == KIRAN


def test_add_bill_accepts_36_characters_and_refuses_37(people):
    longest = "B" * 36
    people.add_bill(BillSides(longest, KIRAN.company, MEERA.company))

    with pytest.raises(InvalidRequestError):
        people.add_bill(BillSides("B" * 37, KIRAN.company, MEERA.company))

    listed = [sides.bill_id for sides in people.bills_of(MEERA.company)]
    assert listed == [longest, BILL.bill_id, REVERSED.bill_id]


def test_duplicate_bill_is_refused(people):
    with pytest.raises(InvalidRequestError):
        people.add_bill(BillSides(BILL.bill_id, seller=OMAR.company, buyer=KIRAN.company))
    assert people.bill(BILL.bill_id) == BILL


def test_failed_send_reaches_the_caller_and_counts_toward_the_limit(people, path, clock):
    def fail(person, code):
        raise ConnectionError("send failed")

    failing = People(path, clock=clock, send_code=fail)
    invite = failing.invite(KIRAN.id)
    for _ in range(5):
        with pytest.raises(ConnectionError):
            failing.request_code(invite)
    refused(failing.request_code, invite)


def test_set_language_shows_in_the_session_and_the_next_code(people, sent):
    session = join(people, sent)
    people.set_language(KIRAN.id, Language.TE)
    assert people.person(session).language is Language.TE
    people.request_code(people.invite(KIRAN.id))
    assert sent[-1][0].language is Language.TE


def test_wrong_tries_at_once_get_only_five_guesses(
    people, sent, monkeypatch, fast_thread_switching
):
    invite = people.invite(KIRAN.id)
    code = new_code(people, sent, invite)
    compared = []
    real = hmac.compare_digest

    def counting(a, b):
        compared.append(1)
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", counting)
    results = race(20, lambda _: people.confirm(invite, wrong(code)))
    assert [type(result) for result in results] == [JoinError] * 20
    assert len(compared) == 5
    refused(people.confirm, invite, code)


def test_five_wrong_tries_at_once_are_all_counted(people, sent, fast_thread_switching):
    invite = people.invite(KIRAN.id)
    code = new_code(people, sent, invite)
    results = race(5, lambda _: people.confirm(invite, wrong(code)))
    assert [type(result) for result in results] == [JoinError] * 5
    refused(people.confirm, invite, code)


def test_right_code_confirmed_at_once_opens_one_session(people, sent, fast_thread_switching):
    invite = people.invite(KIRAN.id)
    code = new_code(people, sent, invite)
    results = race(8, lambda _: people.confirm(invite, code))
    assert sorted(type(result).__name__ for result in results) == ["JoinError"] * 7 + ["str"]


def test_code_requests_at_once_send_only_five(people, sent, fast_thread_switching):
    invite = people.invite(KIRAN.id)
    results = race(12, lambda _: people.request_code(invite))
    assert sorted(type(result).__name__ for result in results) == (
        ["JoinError"] * 7 + ["NoneType"] * 5
    )
    assert len(sent) == 5


def test_member_side_follows_the_company(people):
    assert people.member(KIRAN, BILL.bill_id) == Member(
        "BILL-101", Side.SELLER, Role.OWNER, "kiran"
    )
    assert people.member(MEERA, BILL.bill_id) == Member("BILL-101", Side.BUYER, Role.OWNER, "meera")
    assert people.member(KIRAN, REVERSED.bill_id) == Member(
        "BILL-102", Side.BUYER, Role.OWNER, "kiran"
    )


def test_stranger_is_not_a_member(people):
    assert people.member(OMAR, BILL.bill_id) is None
    assert people.member(KIRAN, "BILL-UNKNOWN") is None


def test_bill_returns_the_companies_and_refuses_an_unknown_bill(people):
    assert people.bill(BILL.bill_id) == BILL
    with pytest.raises(InvalidRequestError):
        people.bill("BILL-UNKNOWN")


def test_bill_with_one_company_on_both_sides_is_refused(people):
    with pytest.raises(InvalidRequestError):
        people.add_bill(BillSides("BILL-SELF", seller=KIRAN.company, buyer=KIRAN.company))
    with pytest.raises(InvalidRequestError):
        people.bill("BILL-SELF")


def test_bills_lists_only_the_companys_bills_in_bill_id_order(people):
    earlier = BillSides("BILL-100", seller=KIRAN.company, buyer=OMAR.company)
    people.add_bill(earlier)
    assert people.bills(KIRAN) == (earlier, BILL, REVERSED)
    assert people.bills(OMAR) == (earlier, UNRELATED)
    assert people.bills(Person("nobody", "No Test", "No Test Co", Language.EN)) == ()


def test_languages_covers_the_people_of_both_companies(people):
    assert people.languages(BILL.bill_id) == {Language.EN, Language.TE, Language.HI}
    assert people.languages(UNRELATED.bill_id) == {Language.EN}


def test_bills_of_lists_a_companys_bills_in_bill_id_order(people):
    assert people.bills_of(KIRAN.company) == (BILL, REVERSED)
    assert people.bills_of(OMAR.company) == (UNRELATED,)
    assert people.bills_of("No Test Co") == ()


def test_owner_language_is_what_the_companys_person_reads(people):
    assert people.owner_language(MEERA.company) is Language.HI
    people.set_language(MEERA.id, Language.TE)
    assert people.owner_language(MEERA.company) is Language.TE


def test_owner_language_of_a_company_with_nobody_is_refused(people):
    with pytest.raises(InvalidRequestError):
        people.owner_language("No Test Co")


def test_people_survive_reopening_the_file(people, open_people, sent):
    session = join(people, sent)
    invite = people.invite(MEERA.id)
    code = new_code(people, sent, invite)
    people.set_language(KIRAN.id, Language.HI)
    again = open_people()
    assert again.person(session).language is Language.HI
    assert again.bill(BILL.bill_id) == BILL
    assert again.member(MEERA, BILL.bill_id).side is Side.BUYER
    assert again.person(again.confirm(invite, code)) == MEERA


def test_wrong_tries_and_code_limit_survive_reopening_the_file(people, open_people, sent):
    invite = people.invite(KIRAN.id)
    codes = [new_code(people, sent, invite) for _ in range(5)]
    guess_wrong(people, invite, codes[-1], 5)
    again = open_people()
    refused(again.confirm, invite, codes[-1])
    refused(again.request_code, invite)


def test_expired_code_link_and_session_stay_expired(people, sent, clock):
    session = join(people, sent)
    invite = people.invite(MEERA.id)
    code = new_code(people, sent, invite)
    clock.now += CODE_LIFE + TICK
    refused(people.confirm, invite, code)
    clock.now += INVITE_LIFE
    assert people.person(session) is None
    refused(people.request_code, invite)


def test_codes_older_than_an_hour_no_longer_count(people, sent, clock):
    invite = people.invite(KIRAN.id)
    for _ in range(5):
        people.request_code(invite)
    clock.now += 2 * HOUR
    assert people.confirm(invite, new_code(people, sent, invite))


@pytest.mark.parametrize("highest", [True, False], ids=["highest", "lowest"])
def test_codes_are_drawn_from_exactly_the_six_digit_range(people, sent, monkeypatch, highest):
    monkeypatch.setattr(secrets, "randbelow", lambda bound: bound - 1 if highest else 0)
    code = new_code(people, sent, people.invite(KIRAN.id))
    assert code == ("999999" if highest else "000000")


def test_equal_company_names_are_one_company_even_as_separate_strings(people):
    copy = "".join(["Asha Test ", "Mills"])
    with pytest.raises(InvalidRequestError):
        people.add_bill(BillSides("BILL-SELF", seller=KIRAN.company, buyer=copy))


@pytest.mark.parametrize("record", [KIRAN, BILL], ids=["person", "bill"])
def test_people_and_bills_cannot_be_changed_in_place(record):
    with pytest.raises(FrozenInstanceError):
        setattr(record, next(iter(vars(record))), "changed")


def test_secrets_are_not_in_the_database_file(people, sent, path, monkeypatch):
    # A pinned code cannot collide with the microseconds of a stored time.
    monkeypatch.setattr(secrets, "randbelow", lambda _: 918273)
    invite = people.invite(KIRAN.id)
    code = new_code(people, sent, invite)
    unused = path.read_bytes()
    session = people.confirm(invite, code)
    saved = unused + b"".join(file.read_bytes() for file in path.parent.iterdir())
    for secret in (invite, code, session):
        assert secret.encode() not in saved
