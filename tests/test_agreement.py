import sqlite3
from contextlib import closing
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, timedelta

import pytest
from conftest import NOW, make_invoice, race

from remit.agreement import (
    Agreements,
    AlreadyAgreedError,
    EventKind,
    Member,
    OfferClosedError,
    OfferStatus,
    OverLimitError,
    Role,
    Side,
    StaleOfferError,
    Terms,
)
from remit.erp import DocStatus, Principal, StandInErp
from remit.errors import InvalidRequestError, PermissionDeniedError, UpstreamTimeoutError
from remit.money import Money

BILL = "BILL-101"
SELLER = Member(BILL, Side.SELLER, Role.OWNER, "kiran")
BUYER = Member(BILL, Side.BUYER, Role.OWNER, "meera")
SELLER_2 = Member(BILL, Side.SELLER, Role.OWNER, "ravi")
SELLER_AGENT = Member(BILL, Side.SELLER, Role.AGENT, "seller-agent")
BUYER_AGENT = Member(BILL, Side.BUYER, Role.AGENT, "buyer-agent")
OUTSTANDING = Money(48_000_00)
FOUND_AND_DAMAGED = Terms(
    Money(30_000_00), "UTR-TEST-1", Money(3_000_00), "One box arrived damaged"
)
PLAIN = Terms()
TO_PAY = Money(15_000_00)
WEEK = timedelta(days=7)


class ChangeableErp(StandInErp):
    """A StandInErp whose reads can have single invoice fields overridden."""

    changes: dict[str, object] = {}  # noqa: RUF012  replaced per instance, never mutated

    def get_invoice(self, invoice_id):
        return replace(super().get_invoice(invoice_id), **self.changes)


@pytest.fixture
def erp(clock):
    return ChangeableErp(
        clock=clock,
        invoices=[
            make_invoice(BILL, OUTSTANDING),
            make_invoice("BILL-102", OUTSTANDING),
            make_invoice("BILL-DRAFT", OUTSTANDING, DocStatus.DRAFT),
            make_invoice("BILL-CANCELLED", OUTSTANDING, DocStatus.CANCELLED),
        ],
    )


@pytest.fixture
def path(tmp_path):
    return tmp_path / "agreements.db"


@pytest.fixture
def deals(path, erp, clock):
    return Agreements(path, erp=erp, clock=clock)


def kinds(deals, member=SELLER):
    return [event.kind for event in deals.history(member)]


def approvals(deals):
    return [event for event in deals.history(SELLER) if event.kind is EventKind.APPROVED]


def agree(deals, terms=FOUND_AND_DAMAGED):
    offer = deals.offer(SELLER, terms)
    deals.approve(SELLER, offer.id)
    return deals.approve(BUYER, offer.id)


def pay_a_thousand(erp):
    erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=BILL, amount=Money(1_000_00), reference_no="pay_A"
    )


def assert_closed(action, member, offer_id, status):
    with pytest.raises(OfferClosedError) as caught:
        action(member, offer_id)
    assert caught.value.status is status


# Task 1: limits, offers and the private record


def test_offer_leaves_fifteen_thousand_to_pay(deals):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)

    assert offer.to_pay == TO_PAY
    assert offer.status is OfferStatus.OPEN
    assert offer.approved_by == frozenset()
    assert offer.expires_at == NOW + WEEK


def test_offer_carries_the_bill_terms_and_maker(deals):
    offer = deals.offer(BUYER, FOUND_AND_DAMAGED)

    assert (offer.bill_id, offer.outstanding, offer.made_by) == (BILL, OUTSTANDING, Side.BUYER)
    assert offer.terms == FOUND_AND_DAMAGED
    assert deals.current(SELLER) == offer


def test_offer_and_limit_are_recorded_with_who_and_how_much(deals):
    deals.set_limit(SELLER, TO_PAY)
    offer = deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED)

    assert [
        (e.at, e.kind, e.side, e.role, e.actor_id, e.offer_id, e.amount)
        for e in deals.history(SELLER)
    ] == [
        (NOW, EventKind.LIMIT_SET, Side.SELLER, Role.OWNER, "kiran", None, TO_PAY),
        (NOW, EventKind.OFFERED, Side.SELLER, Role.AGENT, "seller-agent", offer.id, TO_PAY),
    ]


def test_seller_agent_may_offer_exactly_the_limit(deals):
    deals.set_limit(SELLER, TO_PAY)

    assert deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED).to_pay == TO_PAY


def test_buyer_agent_may_offer_exactly_the_limit(deals):
    deals.set_limit(BUYER, TO_PAY)

    assert deals.offer(BUYER_AGENT, FOUND_AND_DAMAGED).to_pay == TO_PAY


def test_seller_agent_is_refused_below_the_limit(deals):
    deals.set_limit(SELLER, Money(15_000_01))

    with pytest.raises(OverLimitError) as caught:
        deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED)

    assert deals.current(SELLER) is None
    for digits in ("15000", "15,000", "1500001"):
        assert digits not in str(caught.value)


def test_buyer_agent_is_refused_above_the_limit(deals):
    deals.set_limit(BUYER, Money(14_999_99))

    with pytest.raises(OverLimitError):
        deals.offer(BUYER_AGENT, FOUND_AND_DAMAGED)


def test_refused_offer_leaves_the_open_offer_current(deals):
    standing = deals.offer(BUYER, FOUND_AND_DAMAGED)
    deals.set_limit(SELLER, Money(20_000_00))

    with pytest.raises(OverLimitError):
        deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED)

    assert deals.current(SELLER) == standing
    assert kinds(deals) == [EventKind.OFFERED, EventKind.LIMIT_SET, EventKind.REFUSED]


@pytest.mark.parametrize("agent", [SELLER_AGENT, BUYER_AGENT])
def test_agent_without_a_limit_cannot_offer(deals, agent):
    with pytest.raises(OverLimitError):
        deals.offer(agent, FOUND_AND_DAMAGED)

    assert deals.current(agent) is None
    assert kinds(deals, agent) == [EventKind.REFUSED]


def test_other_sides_limit_does_not_let_an_agent_offer(deals):
    deals.set_limit(BUYER, OUTSTANDING)

    with pytest.raises(OverLimitError):
        deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED)


def test_owner_may_offer_past_the_limit(deals):
    deals.set_limit(SELLER, OUTSTANDING)

    assert deals.offer(SELLER, FOUND_AND_DAMAGED).to_pay == TO_PAY


def test_agent_cannot_set_a_limit(deals):
    with pytest.raises(PermissionDeniedError):
        deals.set_limit(SELLER_AGENT, TO_PAY)

    assert deals.history(SELLER) == ()


def test_newest_limit_counts(deals):
    deals.set_limit(SELLER, Money(10_000_00))
    deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED)
    deals.set_limit(SELLER, Money(20_000_00))

    with pytest.raises(OverLimitError):
        deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED)


def test_other_side_never_sees_a_limit_or_a_refusal(deals):
    deals.set_limit(SELLER, OUTSTANDING)
    with pytest.raises(OverLimitError):
        deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED)

    assert deals.history(BUYER) == ()
    assert deals.history(BUYER_AGENT) == ()
    assert kinds(deals, SELLER) == [EventKind.LIMIT_SET, EventKind.REFUSED]
    assert kinds(deals, SELLER_AGENT) == [EventKind.LIMIT_SET, EventKind.REFUSED]


def test_member_of_another_bill_sees_nothing(deals):
    deals.set_limit(SELLER, TO_PAY)
    deals.offer(SELLER, FOUND_AND_DAMAGED)
    outsider = replace(SELLER, bill_id="BILL-102")

    assert deals.current(outsider) is None
    assert deals.history(outsider) == ()


@pytest.mark.parametrize(
    "terms",
    [
        Terms(paid_earlier=Money(48_000_01), bank_reference="UTR-TEST-1"),
        Terms(taken_off=Money(48_000_01), reason="Damaged"),
        Terms(Money(30_000_00), "UTR-TEST-1", Money(18_000_01), "Damaged"),
        Terms(paid_earlier=Money(1)),
        Terms(paid_earlier=Money(1), bank_reference="   "),
        Terms(taken_off=Money(1)),
        Terms(taken_off=Money(1), reason=" \n"),
        Terms(paid_earlier=Money(1), bank_reference="U" * 65),
        Terms(bank_reference="U" * 65),
        Terms(taken_off=Money(1), reason="r" * 501),
        Terms(reason="r" * 501),
    ],
)
def test_bad_terms_are_refused(deals, terms):
    deals.offer(SELLER, PLAIN)
    before = deals.history(SELLER)

    with pytest.raises(InvalidRequestError):
        deals.offer(SELLER, terms)

    assert deals.history(SELLER) == before


def test_text_at_the_length_limits_is_accepted(deals):
    terms = Terms(Money(1), "U" * 64, Money(1), "r" * 500)

    assert deals.offer(SELLER, terms).terms == terms


@pytest.mark.parametrize("bill_id", ["BILL-999", "BILL-DRAFT", "BILL-CANCELLED"])
def test_offer_on_an_unknown_or_unsubmitted_bill_is_refused(deals, bill_id):
    member = replace(SELLER, bill_id=bill_id)

    with pytest.raises(InvalidRequestError):
        deals.offer(member, PLAIN)

    assert deals.history(member) == ()


def test_fully_paid_bill_leaves_zero_to_pay(deals):
    offer = deals.offer(SELLER, Terms(paid_earlier=OUTSTANDING, bank_reference="UTR-TEST-1"))

    assert offer.to_pay == Money(0)


def test_new_offer_replaces_the_open_one(deals):
    deals.offer(SELLER, PLAIN)
    newer = deals.offer(BUYER, FOUND_AND_DAMAGED)

    assert deals.current(SELLER) == newer


def test_reason_text_is_kept_exactly(deals):
    reason = "'); DROP TABLE events;-- పెట్టె పాడైంది"
    deals.offer(SELLER, Terms(taken_off=Money(1), reason=reason))

    assert deals.current(BUYER).terms.reason == reason


@pytest.mark.parametrize("statement", ["UPDATE events SET body = '{}'", "DELETE FROM events"])
def test_record_cannot_be_edited_or_deleted(deals, path, statement):
    deals.offer(SELLER, PLAIN)
    before = deals.history(SELLER)

    with closing(sqlite3.connect(path)) as db, pytest.raises(sqlite3.IntegrityError):
        db.execute(statement)

    assert deals.history(SELLER) == before


# Task 2: two approvals


@pytest.mark.parametrize(("first", "second"), [(SELLER, BUYER), (BUYER, SELLER)])
def test_both_owners_agree(deals, first, second):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)

    assert deals.approve(first, offer.id).status is OfferStatus.OPEN
    agreed = deals.approve(second, offer.id)

    assert agreed.status is OfferStatus.AGREED
    assert agreed.to_pay == TO_PAY
    assert agreed.approved_by == {Side.SELLER, Side.BUYER}
    assert deals.current(BUYER) == agreed


@pytest.mark.parametrize("agent", [SELLER_AGENT, BUYER_AGENT])
def test_agent_cannot_approve_or_reject(deals, agent):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)

    with pytest.raises(PermissionDeniedError):
        deals.approve(agent, offer.id)
    with pytest.raises(PermissionDeniedError):
        deals.reject(agent, offer.id)

    assert deals.current(SELLER) == offer
    assert kinds(deals) == [EventKind.OFFERED]


def test_one_side_cannot_approve_for_both(deals):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)
    deals.approve(SELLER, offer.id)

    again = deals.approve(SELLER_2, offer.id)

    assert again.status is OfferStatus.OPEN
    assert again.approved_by == {Side.SELLER}
    assert [event.actor_id for event in approvals(deals)] == ["kiran"]


def test_double_tap_saves_one_approval(deals):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)

    first = deals.approve(SELLER, offer.id)

    assert deals.approve(SELLER, offer.id) == first
    assert len(approvals(deals)) == 1


def test_approving_an_agreed_offer_again_saves_nothing(deals):
    agreed = agree(deals)

    assert deals.approve(SELLER, agreed.id) == agreed
    assert len(approvals(deals)) == 2


@pytest.mark.parametrize("offer_id", ["other bill", "no such id", "limit row"])
def test_offer_from_another_bill_cannot_be_approved(deals, offer_id):
    deals.set_limit(SELLER, TO_PAY)  # first row, seq 1, is not an offer
    other = deals.offer(replace(SELLER, bill_id="BILL-102"), PLAIN)
    wanted = {"other bill": other.id, "no such id": 999, "limit row": 1}[offer_id]

    with pytest.raises(InvalidRequestError):
        deals.approve(SELLER, wanted)
    with pytest.raises(InvalidRequestError):
        deals.reject(SELLER, wanted)

    assert kinds(deals) == [EventKind.LIMIT_SET]


@pytest.mark.parametrize("rejecter", [SELLER, BUYER])
def test_rejected_offer_cannot_be_approved(deals, rejecter):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)
    deals.approve(SELLER, offer.id)

    assert deals.reject(rejecter, offer.id).status is OfferStatus.REJECTED

    assert_closed(deals.approve, BUYER, offer.id, OfferStatus.REJECTED)
    assert_closed(deals.reject, BUYER, offer.id, OfferStatus.REJECTED)
    assert kinds(deals) == [EventKind.OFFERED, EventKind.APPROVED, EventKind.REJECTED]
    rejection = deals.history(BUYER)[-1]
    assert (rejection.actor_id, rejection.offer_id, rejection.amount) == (
        rejecter.id,
        offer.id,
        TO_PAY,
    )


def test_rejected_wins_over_replaced_and_expired(deals, clock):
    offer = deals.offer(SELLER, PLAIN)
    deals.reject(BUYER, offer.id)
    deals.offer(SELLER, PLAIN)
    clock.now = offer.expires_at

    assert_closed(deals.approve, SELLER, offer.id, OfferStatus.REJECTED)


def test_replaced_offer_cannot_be_approved(deals):
    old = deals.offer(SELLER, PLAIN)
    deals.approve(SELLER, old.id)
    new = deals.offer(BUYER, FOUND_AND_DAMAGED)

    assert_closed(deals.approve, BUYER, old.id, OfferStatus.REPLACED)
    assert_closed(deals.reject, BUYER, old.id, OfferStatus.REPLACED)
    assert deals.current(SELLER).id == new.id
    assert deals.current(SELLER).approved_by == frozenset()


def test_replaced_wins_over_expired(deals, clock):
    old = deals.offer(SELLER, PLAIN)
    deals.offer(SELLER, PLAIN)
    clock.now = old.expires_at

    assert_closed(deals.approve, BUYER, old.id, OfferStatus.REPLACED)


def test_replaced_wins_over_agreed(deals, erp):
    old = agree(deals, PLAIN)
    pay_a_thousand(erp)
    deals.offer(SELLER, PLAIN)

    assert_closed(deals.reject, BUYER, old.id, OfferStatus.REPLACED)


def test_offer_expires_after_seven_days(deals, clock):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)
    clock.now = offer.expires_at - timedelta(microseconds=1)
    assert deals.approve(SELLER, offer.id).status is OfferStatus.OPEN

    clock.now = offer.expires_at

    assert_closed(deals.approve, BUYER, offer.id, OfferStatus.EXPIRED)
    assert_closed(deals.reject, BUYER, offer.id, OfferStatus.EXPIRED)
    clock.now = offer.expires_at + timedelta(microseconds=1)
    assert deals.current(BUYER).status is OfferStatus.EXPIRED
    assert kinds(deals) == [EventKind.OFFERED, EventKind.APPROVED]


def test_agreed_offer_stays_agreed_after_it_expires(deals, clock):
    agreed = agree(deals)
    clock.now = agreed.expires_at + WEEK

    assert deals.current(SELLER).status is OfferStatus.AGREED
    assert_closed(deals.reject, BUYER, agreed.id, OfferStatus.AGREED)
    with pytest.raises(AlreadyAgreedError):
        deals.offer(SELLER, FOUND_AND_DAMAGED)


def test_changed_bill_makes_the_offer_stale(deals, erp):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)
    deals.approve(SELLER, offer.id)
    pay_a_thousand(erp)

    with pytest.raises(StaleOfferError):
        deals.approve(BUYER, offer.id)

    assert len(approvals(deals)) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"outstanding_amount": Money(47_999_99)},
        {"outstanding_amount": Money(48_000_01)},
        {"modified": NOW - timedelta(microseconds=1)},
        {"docstatus": DocStatus.DRAFT},
        {"modified": NOW + timedelta(microseconds=1)},
        {"docstatus": DocStatus.CANCELLED},
    ],
)
def test_each_changed_bill_field_makes_the_offer_stale(deals, erp, change):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)
    erp.changes = change

    with pytest.raises(StaleOfferError):
        deals.approve(SELLER, offer.id)

    assert approvals(deals) == []


def test_agreed_deal_cannot_be_replaced_quietly(deals, erp):
    agreed = agree(deals)

    for member in (SELLER, BUYER):
        with pytest.raises(AlreadyAgreedError):
            deals.offer(member, PLAIN)
    assert deals.current(SELLER) == agreed
    assert kinds(deals).count(EventKind.OFFERED) == 1

    pay_a_thousand(erp)
    new = deals.offer(SELLER, PLAIN)

    assert new.status is OfferStatus.OPEN
    assert new.approved_by == frozenset()
    assert deals.current(BUYER) == new


def test_first_approval_survives_a_restart(deals, path, erp, clock):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)
    deals.approve(SELLER, offer.id)

    restarted = Agreements(path, erp=erp, clock=clock)

    assert restarted.approve(BUYER, offer.id).status is OfferStatus.AGREED


def test_two_instances_on_one_file_share_the_record(deals, path, erp, clock):
    other = Agreements(path, erp=erp, clock=clock)
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)
    other.approve(BUYER, offer.id)

    assert deals.approve(SELLER, offer.id).status is OfferStatus.AGREED
    assert other.history(SELLER) == deals.history(SELLER)


def test_owners_approving_together_make_one_agreement(deals):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)

    results = race(2, lambda i: deals.approve((SELLER, BUYER)[i], offer.id))

    assert not [result for result in results if isinstance(result, Exception)]
    assert deals.current(SELLER).status is OfferStatus.AGREED
    assert len(approvals(deals)) == 2


def test_one_side_tapping_twice_at_once_saves_one_approval(deals):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)

    results = race(8, lambda i: deals.approve((SELLER, SELLER_2)[i % 2], offer.id))

    assert not [result for result in results if isinstance(result, Exception)]
    assert len(approvals(deals)) == 1


def test_record_names_who_approved_and_when(deals, clock):
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)
    clock.now = NOW + timedelta(hours=1)
    deals.approve(SELLER, offer.id)
    clock.now = NOW + timedelta(hours=2)
    deals.approve(BUYER, offer.id)

    assert [(e.actor_id, e.side, e.at, e.offer_id, e.amount) for e in approvals(deals)] == [
        ("kiran", Side.SELLER, NOW + timedelta(hours=1), offer.id, TO_PAY),
        ("meera", Side.BUYER, NOW + timedelta(hours=2), offer.id, TO_PAY),
    ]


# Settled rules


@pytest.mark.parametrize(
    "status", [OfferStatus.REJECTED, OfferStatus.REPLACED, OfferStatus.EXPIRED]
)
def test_repeat_approval_of_a_closed_offer_returns_it_and_saves_nothing(deals, clock, status):
    offer = deals.offer(SELLER, PLAIN)
    deals.approve(SELLER, offer.id)
    if status is OfferStatus.REJECTED:
        deals.reject(BUYER, offer.id)
    elif status is OfferStatus.REPLACED:
        deals.offer(BUYER, PLAIN)
    else:
        clock.now = offer.expires_at
    before = deals.history(SELLER)

    again = deals.approve(SELLER_2, offer.id)

    assert (again.id, again.status) == (offer.id, status)
    assert deals.history(SELLER) == before


def test_repeat_approval_after_the_bill_changed_returns_the_offer(deals, erp):
    offer = deals.offer(SELLER, PLAIN)
    first = deals.approve(SELLER, offer.id)
    pay_a_thousand(erp)

    assert deals.approve(SELLER, offer.id) == first
    assert len(approvals(deals)) == 1


def test_open_offer_on_a_changed_bill_can_be_rejected(deals, erp):
    offer = deals.offer(SELLER, PLAIN)
    pay_a_thousand(erp)

    assert deals.reject(BUYER, offer.id).status is OfferStatus.REJECTED


@pytest.mark.parametrize("status", [OfferStatus.REJECTED, OfferStatus.EXPIRED])
def test_current_returns_the_newest_offer_even_when_closed(deals, clock, status):
    deals.offer(SELLER, PLAIN)
    newest = deals.offer(SELLER, FOUND_AND_DAMAGED)
    if status is OfferStatus.REJECTED:
        deals.reject(BUYER, newest.id)
    else:
        clock.now = newest.expires_at

    current = deals.current(SELLER)

    assert (current.id, current.status) == (newest.id, status)


def test_refusal_records_the_attempted_amount_and_no_offer_id(deals):
    with pytest.raises(OverLimitError):
        deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED)

    (event,) = deals.history(SELLER)
    assert (event.kind, event.offer_id, event.amount) == (EventKind.REFUSED, None, TO_PAY)


def test_agreed_offer_is_reported_before_the_agent_limit(deals):
    agree(deals)
    deals.set_limit(SELLER, OUTSTANDING)
    before = deals.history(SELLER)

    with pytest.raises(AlreadyAgreedError):
        deals.offer(SELLER_AGENT, FOUND_AND_DAMAGED)

    assert deals.history(SELLER) == before


@pytest.mark.parametrize("agreed_first", [True, False])
def test_bad_terms_are_reported_before_agreement_or_limit(deals, agreed_first):
    if agreed_first:
        agree(deals)
    before = deals.history(SELLER)

    with pytest.raises(InvalidRequestError):
        deals.offer(SELLER_AGENT, Terms(taken_off=Money(1)))

    assert deals.history(SELLER) == before


@pytest.mark.parametrize("amount", [None, 100, "150"])
def test_set_limit_refuses_an_amount_that_is_not_money(deals, amount):
    with pytest.raises(InvalidRequestError):
        deals.set_limit(SELLER, amount)

    assert deals.history(SELLER) == ()


def test_buyer_agent_may_offer_below_the_limit(deals):
    deals.set_limit(BUYER, OUTSTANDING)

    assert deals.offer(BUYER_AGENT, FOUND_AND_DAMAGED).to_pay == TO_PAY


def test_newest_offer_stays_open_past_the_small_integer_cache(deals):
    for _ in range(260):
        deals.set_limit(SELLER, TO_PAY)

    offer = deals.offer(SELLER, PLAIN)

    assert offer.id > 256
    assert deals.current(SELLER).status is OfferStatus.OPEN


def test_returned_values_and_members_cannot_be_changed(deals):
    offer = deals.offer(SELLER, PLAIN)
    (event,) = deals.history(SELLER)

    for value, field in ((SELLER, "role"), (PLAIN, "reason"), (offer, "status"), (event, "amount")):
        with pytest.raises(FrozenInstanceError):
            setattr(value, field, None)


def test_erp_and_clock_must_be_named(path, erp, clock):
    with pytest.raises(TypeError):
        Agreements(path, erp, clock)


@pytest.mark.parametrize("call", ["offer", "approve"])
def test_erp_timeout_saves_nothing(deals, erp, monkeypatch, call):
    offer = deals.offer(SELLER, PLAIN)
    before = deals.history(SELLER)

    def time_out(invoice_id):
        raise UpstreamTimeoutError("ERP read timed out")

    monkeypatch.setattr(erp, "get_invoice", time_out)
    method, argument = {"offer": (deals.offer, PLAIN), "approve": (deals.approve, offer.id)}[call]

    with pytest.raises(UpstreamTimeoutError):
        method(SELLER, argument)

    assert deals.history(SELLER) == before


# Review fixes


def test_member_converts_plain_strings_to_enums():
    member = Member(BILL, "seller", "agent", "seller-agent")

    assert member.side is Side.SELLER
    assert member.role is Role.AGENT


def test_string_side_seller_agent_is_still_held_to_the_seller_limit(deals):
    deals.set_limit(SELLER, Money(20_000_00))

    with pytest.raises(OverLimitError):
        deals.offer(Member(BILL, "seller", "agent", "seller-agent"), FOUND_AND_DAMAGED)


@pytest.mark.parametrize(("side", "role"), [("broker", "owner"), ("seller", "admin")])
def test_member_with_an_unknown_side_or_role_is_refused(side, role):
    with pytest.raises(ValueError, match="is not a valid"):
        Member(BILL, side, role, "kiran")


@pytest.mark.parametrize("offer_id", [0, -1, 2**63 - 1, 2**63, -(2**63) - 1, True, "1", 1.0])
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_bad_offer_id_is_refused_and_saves_nothing(deals, action, offer_id):
    assert deals.offer(SELLER, PLAIN).id == 1  # so True, "1" and 1.0 would otherwise match it
    before = deals.history(SELLER)

    with pytest.raises(InvalidRequestError):
        getattr(deals, action)(SELLER, offer_id)

    assert deals.history(SELLER) == before


def test_insert_or_replace_cannot_overwrite_a_row(deals):
    deals.offer(SELLER, PLAIN)
    before = deals.history(SELLER)
    overwrite = (
        "INSERT OR REPLACE INTO events SELECT seq, bill_id, at, kind, side, role,"
        " 'someone-else', private, offer_id, body FROM events WHERE seq = 1"
    )

    with pytest.raises(sqlite3.IntegrityError), deals._transaction() as db:
        db.execute(overwrite)

    assert deals.history(SELLER) == before


@pytest.mark.parametrize("field", ["bank_reference", "reason"])
@pytest.mark.parametrize("value", [None, 1, b"UTR-TEST-1"])
def test_text_that_is_not_a_string_is_refused_as_such(deals, field, value):
    with pytest.raises(InvalidRequestError, match=f"{field} must be a string"):
        deals.offer(SELLER, Terms(**{field: value}))

    assert deals.history(SELLER) == ()


def test_reads_do_not_wait_for_a_writer(deals, path):
    offer = deals.offer(SELLER, PLAIN)

    with closing(sqlite3.connect(path, isolation_level=None)) as writer:
        writer.execute("BEGIN IMMEDIATE")

        assert deals.current(SELLER) == offer
        assert kinds(deals) == [EventKind.OFFERED]

        writer.execute("ROLLBACK")


# Race fix: a bill read before the lock must not replace a deal made on a newer one


@pytest.mark.parametrize(
    "outstanding", [OUTSTANDING, Money(47_000_00)], ids=["same amount", "other amount"]
)
def test_older_bill_read_cannot_replace_a_deal(deals, erp, outstanding):
    agreed = agree(deals)
    before = deals.history(SELLER)
    erp.changes = {
        "modified": NOW - timedelta(microseconds=1),
        "outstanding_amount": outstanding,
    }

    with pytest.raises(AlreadyAgreedError):
        deals.offer(SELLER, PLAIN)

    assert deals.history(SELLER) == before
    assert deals.current(SELLER) == agreed


@pytest.mark.parametrize(
    "change",
    [
        {"outstanding_amount": Money(47_000_00)},
        {"outstanding_amount": Money(47_000_00), "modified": NOW + timedelta(microseconds=1)},
        {"modified": NOW + timedelta(microseconds=1)},
    ],
    ids=["amount, equal time", "amount, later time", "later time only"],
)
def test_changed_bill_that_is_not_older_allows_a_new_offer(deals, erp, change):
    agree(deals)
    erp.changes = change

    offer = deals.offer(SELLER, PLAIN)

    assert offer.status is OfferStatus.OPEN
    assert offer.approved_by == frozenset()
    assert deals.current(BUYER) == offer


# Piece 3: what settlement reads


def test_agreed_returns_the_offer_only_once_both_owners_approve(deals, clock):
    assert deals.agreed(BILL) is None
    offer = deals.offer(SELLER, FOUND_AND_DAMAGED)
    deals.approve(SELLER, offer.id)
    assert deals.agreed(BILL) is None

    agreed = deals.approve(BUYER, offer.id)
    clock.now = agreed.expires_at + WEEK

    assert deals.agreed(BILL) == agreed
    assert deals.agreed("BILL-102") is None


@pytest.mark.parametrize("ending", ["rejected", "expired"])
def test_agreed_is_none_for_a_closed_offer(deals, clock, ending):
    offer = deals.offer(SELLER, PLAIN)
    deals.approve(SELLER, offer.id)
    if ending == "rejected":
        deals.reject(BUYER, offer.id)
    else:
        clock.now = offer.expires_at

    assert deals.agreed(BILL) is None


def test_agreed_is_none_after_a_new_offer_replaces_the_deal(deals, erp):
    agree(deals, PLAIN)
    pay_a_thousand(erp)
    deals.offer(SELLER, PLAIN)

    assert deals.agreed(BILL) is None


def test_matches_the_unchanged_bill_even_after_the_offer_is_replaced(deals, erp):
    offer = deals.offer(SELLER, PLAIN)
    deals.offer(BUYER, FOUND_AND_DAMAGED)
    bill = erp.get_invoice(BILL)

    assert deals.matches(offer.id, bill) is True
    assert deals.matches(offer.id, replace(bill, modified=NOW.astimezone(UTC))) is True


@pytest.mark.parametrize(
    "change",
    [
        {"outstanding_amount": Money(47_999_99)},
        {"modified": NOW + timedelta(microseconds=1)},
        {"modified": NOW - timedelta(microseconds=1)},
        {"docstatus": DocStatus.DRAFT},
        {"docstatus": DocStatus.CANCELLED},
    ],
)
def test_matches_is_false_for_each_changed_bill_field(deals, erp, change):
    offer = deals.offer(SELLER, PLAIN)

    assert deals.matches(offer.id, replace(erp.get_invoice(BILL), **change)) is False
