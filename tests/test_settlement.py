"""From an agreed offer to a paid link and matching records in both companies' books."""

import sqlite3
import threading
from contextlib import closing, suppress
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from conftest import (
    BILL,
    BUYER,
    CUSTOMER,
    NOW,
    OUTSTANDING,
    SELLER,
    SELLER_AGENT,
    TERMS,
    Clock,
    make_invoice,
    race,
)
from hypothesis import example, given, settings
from hypothesis import strategies as st

from remit.agreement import Agreements, Member, Role, Side, Terms
from remit.case import CaseState
from remit.erp import DocStatus, EntryKind, Principal, StandInErp
from remit.errors import (
    Fault,
    InvalidRequestError,
    PermissionDeniedError,
    UpstreamError,
    UpstreamTimeoutError,
)
from remit.money import Money
from remit.razorpay import LinkPayment, LinkStatus, SimulatedRazorpay
from remit.settlement import Settlement
from remit.settlement_steps import StepLog

OTHER = "BILL-102"
BILLS = tuple(f"BILL-{n}" for n in range(101, 109))
BUYER_AGENT = Member(BILL, Side.BUYER, Role.AGENT, "buyer-agent")
TO_PAY = Money(15_000_00)
NOTHING = Money(0)
ONE_RUPEE = Money(100)
WEEK = timedelta(days=7)
ALL_PAID_EARLIER = Terms(OUTSTANDING, "UTR-TEST-1")
ALL_TAKEN_OFF = Terms(taken_off=OUTSTANDING, reason="Damaged")
NOTHING_LEFT = Terms(Money(45_000_00), "UTR-TEST-1", Money(3_000_00), "Damaged")


class AlteredRazorpay(SimulatedRazorpay):
    """Reads every link back with `changes` applied, for shapes the simulator cannot make."""

    def __init__(self, *, clock):
        super().__init__(clock=clock)
        self.changes: dict[str, object] = {}

    def fetch(self, link_id):
        return replace(super().fetch(link_id), **self.changes)

    def fetch_by_reference_id(self, reference_id):
        link = super().fetch_by_reference_id(reference_id)
        return None if link is None else replace(link, **self.changes)


@dataclass
class Deal:
    path: Path
    clock: Clock
    seller_erp: StandInErp
    buyer_erp: StandInErp
    razorpay: AlteredRazorpay

    def __post_init__(self):
        self.restart()

    def restart(self):
        self.agreements = Agreements(self.path, erp=self.seller_erp, clock=self.clock)
        self.settlement = Settlement(
            self.path,
            agreements=self.agreements,
            seller_erp=self.seller_erp,
            buyer_erp=self.buyer_erp,
            razorpay=self.razorpay,
            clock=self.clock,
        )

    def agree(self, terms=TERMS, bill=BILL):
        seller, buyer = replace(SELLER, bill_id=bill), replace(BUYER, bill_id=bill)
        offer = self.agreements.offer(seller, terms)
        self.agreements.approve(seller, offer.id)
        return self.agreements.approve(buyer, offer.id)

    def advance(self, bill=BILL):
        self.settlement.advance(bill, CUSTOMER)

    def try_advance(self):
        # The contract leaves open whether an upstream failure is raised or swallowed.
        with suppress(UpstreamError):
            self.advance()

    def link(self, seq=1, bill=BILL):
        return self.razorpay.fetch_by_reference_id(f"{bill}-{seq}")

    def pay(self, seq=1):
        link = self.link(seq)
        return self.razorpay.simulate_customer_payment(link.id, link.amount)

    def to_link(self, terms=TERMS):
        offer = self.agree(terms)
        self.advance()
        return offer

    def to_paid(self):
        offer = self.to_link()
        payment = self.pay()
        self.advance()
        return offer, payment

    def view(self, member=BUYER):
        return self.settlement.view(member)

    def close(self, member=SELLER):
        return self.settlement.record_and_close(member)

    def seq(self, bill=BILL):
        return self.settlement.visible_seq(bill)


def books(clock, outstanding=OUTSTANDING, docstatus=DocStatus.SUBMITTED):
    return StandInErp(
        clock=clock, invoices=[make_invoice(bill, outstanding, docstatus) for bill in BILLS]
    )


def make_deal(folder, clock, outstanding=OUTSTANDING):
    return Deal(
        Path(folder) / "remit.db",
        clock,
        books(clock, outstanding),
        books(clock, outstanding),
        AlteredRazorpay(clock=clock),
    )


@pytest.fixture
def deal(tmp_path, clock):
    return make_deal(tmp_path, clock)


def recorded(erp, bill=BILL):
    _, entries = erp.invoice_snapshot(bill)
    return sorted(((e.kind, e.amount, e.reference_no) for e in entries), key=lambda e: e[2])


def expected(offer_id, payment_id):
    entries = [
        (EntryKind.PAYMENT, Money(30_000_00), f"UTR-TEST-1#{BILL}"),
        (EntryKind.CREDIT, Money(3_000_00), f"CREDIT-{BILL}-{offer_id}"),
        (EntryKind.PAYMENT, TO_PAY, payment_id),
    ]
    return sorted(entries, key=lambda e: e[2])


def assert_both_books(deal, entries, left=NOTHING):
    for erp in (deal.seller_erp, deal.buyer_erp):
        assert recorded(erp) == entries
        assert erp.get_invoice(BILL).outstanding_amount == left


def pay_elsewhere(erp, amount=ONE_RUPEE):
    return erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=BILL, amount=amount, reference_no="pay_elsewhere"
    )


def touch(deal, erp):
    """Change the bill's modified time and nothing else."""
    deal.clock.now += timedelta(minutes=1)
    entry = pay_elsewhere(erp)
    erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)


def raise_timeout(*args, **kwargs):
    raise UpstreamTimeoutError("read timed out")


def meet_first(monkeypatch, target, name):
    """Hold the first two callers of `target.name` together, so unlocked code overlaps."""
    real = getattr(target, name)
    barrier = threading.Barrier(2)

    def held(*args, **kwargs):
        with suppress(threading.BrokenBarrierError):
            barrier.wait(timeout=0.2)
        return real(*args, **kwargs)

    monkeypatch.setattr(target, name, held)


def assert_escalated(deal, links):
    assert deal.view(BUYER).state is CaseState.ESCALATED
    assert deal.view(SELLER).state is CaseState.ESCALATED
    assert deal.view(BUYER).pay_url is None
    seq = deal.seq()
    deal.advance()
    assert deal.seq() == seq
    assert deal.razorpay.link_count == links
    with pytest.raises(InvalidRequestError):
        deal.close()


# The plan's tests


def test_bill_101_closes_with_matching_records(deal):
    offer = deal.to_link()
    assert deal.view().state is CaseState.LINK_ISSUED
    assert deal.view().pay_url == f"/demo/pay/{deal.link().id}"

    payment = deal.pay()
    deal.advance()
    assert deal.view().state is CaseState.PAID_PENDING_POSTING
    assert deal.view().paid == TO_PAY

    view = deal.close()

    assert (view.state, view.paid, view.outstanding, view.pay_url) == (
        CaseState.CLOSED,
        TO_PAY,
        NOTHING,
        None,
    )
    assert_both_books(deal, expected(offer.id, payment.payment_id))


def test_nothing_happens_before_agreement(deal, clock):
    def assert_untouched():
        deal.advance()
        view = deal.view()
        assert (view.state, view.pay_url, view.paid) == (CaseState.OPEN, None, NOTHING)
        assert view.outstanding == OUTSTANDING
        assert deal.razorpay.sent == []
        assert deal.seq() == 0

    assert_untouched()
    offer = deal.agreements.offer(SELLER, TERMS)
    assert_untouched()
    deal.agreements.approve(SELLER, offer.id)
    assert_untouched()
    clock.now = offer.expires_at
    assert_untouched()
    deal.agreements.reject(BUYER, deal.agreements.offer(SELLER, TERMS).id)
    assert_untouched()


@pytest.mark.parametrize(
    ("outstanding", "terms", "to_pay"),
    [
        (OUTSTANDING, TERMS, TO_PAY),
        (Money(5_00_000_00), Terms(), Money(5_00_000_00)),  # above an agent's own link cap
        (Money(1), Terms(), Money(1)),
    ],
)
def test_link_is_for_exactly_the_agreed_amount(tmp_path, clock, outstanding, terms, to_pay):
    deal = make_deal(tmp_path, clock, outstanding)

    deal.to_link(terms)

    (sent,) = deal.razorpay.sent
    assert sent["amount"] == to_pay.paise
    assert sent["reference_id"] == f"{BILL}-1"
    assert sent["customer"] == {"name": CUSTOMER}
    assert sent["expire_by"] == int((NOW + WEEK).timestamp())


def test_timeout_after_create_makes_no_second_link(deal):
    deal.agree()
    deal.razorpay.inject_fault("create_link", Fault.TIMEOUT_AFTER_APPLY)

    deal.try_advance()
    assert deal.view().state is CaseState.OPEN

    deal.advance()

    assert deal.view().state is CaseState.LINK_ISSUED
    assert deal.view().pay_url == deal.link().short_url
    assert deal.razorpay.link_count == 1
    assert len(deal.razorpay.sent) == 1


def test_failure_before_create_is_retried_with_the_same_reference(deal):
    deal.agree()
    deal.razorpay.inject_fault("create_link", Fault.FAIL_BEFORE_APPLY)

    deal.try_advance()
    assert deal.view().state is CaseState.OPEN
    assert deal.razorpay.link_count == 0

    deal.advance()

    assert deal.view().state is CaseState.LINK_ISSUED
    assert deal.link().reference_id == f"{BILL}-1"
    assert deal.razorpay.link_count == 1


def test_request_is_saved_before_razorpay_is_called(deal, monkeypatch):
    deal.agree()
    saved = []

    def crash(**kwargs):
        saved.append(deal.seq())  # a second connection sees only what is committed
        raise RuntimeError("process died")

    monkeypatch.setattr(deal.razorpay, "create_link", crash)
    with pytest.raises(RuntimeError, match="process died"):
        deal.advance()

    assert saved[0] > 0


def test_advance_twice_repeats_nothing(deal):
    deal.to_link()
    linked = deal.seq()
    deal.advance()
    assert (deal.seq(), len(deal.razorpay.sent)) == (linked, 1)

    deal.pay()
    deal.advance()
    paid = deal.seq()
    deal.advance()
    assert deal.seq() == paid

    deal.close()
    closed = deal.seq()
    deal.advance()
    assert (deal.seq(), len(deal.razorpay.sent)) == (closed, 1)
    assert deal.view().state is CaseState.CLOSED


@pytest.mark.parametrize("change", ["paid elsewhere", "modified only", "cancelled"])
def test_changed_bill_escalates_without_a_link(deal, monkeypatch, change):
    deal.agree()
    if change == "paid elsewhere":
        pay_elsewhere(deal.seller_erp)
    elif change == "modified only":
        touch(deal, deal.seller_erp)
    else:
        real = deal.seller_erp.get_invoice
        monkeypatch.setattr(
            deal.seller_erp,
            "get_invoice",
            lambda bill: replace(real(bill), docstatus=DocStatus.CANCELLED),
        )

    deal.advance()

    assert deal.razorpay.sent == []
    assert_escalated(deal, links=0)


@pytest.mark.parametrize("terms", [NOTHING_LEFT, ALL_PAID_EARLIER, ALL_TAKEN_OFF])
def test_nothing_left_to_pay_skips_the_link(deal, terms):
    offer = deal.to_link(terms)

    view = deal.view()
    assert (view.state, view.pay_url, view.paid) == (CaseState.PAID_PENDING_POSTING, None, NOTHING)
    assert deal.razorpay.sent == []

    assert deal.close().state is CaseState.CLOSED

    parts = [
        (EntryKind.PAYMENT, terms.paid_earlier, f"UTR-TEST-1#{BILL}"),
        (EntryKind.CREDIT, terms.taken_off, f"CREDIT-{BILL}-{offer.id}"),
    ]
    above_zero = sorted((p for p in parts if p[1] != NOTHING), key=lambda e: e[2])
    assert_both_books(deal, above_zero)


def test_expired_link_is_replaced_with_the_next_number(deal, clock):
    deal.to_link()
    first = deal.link()

    clock.now = first.expire_by - timedelta(seconds=1)
    deal.advance()
    assert deal.razorpay.link_count == 1

    clock.now = first.expire_by
    deal.advance()

    second = deal.link(2)
    assert second.status is LinkStatus.CREATED
    assert (second.amount, second.expire_by) == (TO_PAY, clock.now + WEEK)
    assert deal.view().pay_url == second.short_url
    assert deal.razorpay.link_count == 2


def test_replay_after_two_expired_links_is_still_link_issued(deal, clock):
    deal.to_link()
    for seq in (2, 3):
        clock.now += WEEK
        deal.advance()
        assert deal.link(seq) is not None

    deal.restart()

    assert deal.view().state is CaseState.LINK_ISSUED
    assert deal.view().pay_url == deal.link(3).short_url
    deal.pay(3)
    deal.advance()
    assert deal.view().state is CaseState.PAID_PENDING_POSTING
    assert deal.razorpay.link_count == 3


@pytest.mark.parametrize("member", [BUYER, BUYER_AGENT, SELLER_AGENT])
def test_buyer_and_agents_cannot_record_and_close(deal, member):
    deal.to_paid()

    with pytest.raises(PermissionDeniedError):
        deal.close(member)

    assert deal.view().state is CaseState.PAID_PENDING_POSTING
    assert_both_books(deal, [], left=OUTSTANDING)


@pytest.mark.parametrize("stage", ["no agreement", "agreed, no step", "link open"])
def test_record_and_close_in_the_wrong_state_is_refused(deal, stage):
    if stage != "no agreement":
        deal.agree()
    if stage == "link open":
        deal.advance()
    seq = deal.seq()

    with pytest.raises(InvalidRequestError):
        deal.close()

    assert deal.seq() == seq
    assert_both_books(deal, [], left=OUTSTANDING)


def test_close_twice_records_once(deal):
    offer, payment = deal.to_paid()
    first = deal.close()
    seq = deal.seq()

    assert deal.close() == first

    assert first.state is CaseState.CLOSED
    assert deal.seq() == seq
    assert_both_books(deal, expected(offer.id, payment.payment_id))


@pytest.mark.parametrize("operation", ["record_payment", "record_credit"])
def test_close_continues_after_a_failure_halfway(deal, operation):
    offer, payment = deal.to_paid()
    deal.buyer_erp.inject_fault(operation, Fault.FAIL_BEFORE_APPLY)

    with pytest.raises(UpstreamError) as failed:
        deal.close()

    assert failed.value.retryable is True
    assert deal.view().state is CaseState.PAID_PENDING_POSTING
    assert deal.close().state is CaseState.CLOSED
    assert_both_books(deal, expected(offer.id, payment.payment_id))


@pytest.mark.parametrize("side", ["seller_erp", "buyer_erp"])
@pytest.mark.parametrize("operation", ["record_payment", "record_credit"])
def test_close_after_a_timeout_that_applied_records_once(deal, side, operation):
    offer, payment = deal.to_paid()
    getattr(deal, side).inject_fault(operation, Fault.TIMEOUT_AFTER_APPLY)

    with pytest.raises(UpstreamTimeoutError):
        deal.close()

    assert deal.view().state is CaseState.PAID_PENDING_POSTING
    assert deal.close().state is CaseState.CLOSED
    assert_both_books(deal, expected(offer.id, payment.payment_id))


@pytest.mark.parametrize("side", ["seller_erp", "buyer_erp"])
def test_close_with_a_bill_still_outstanding_can_be_pressed_again(deal, monkeypatch, side):
    offer, payment = deal.to_paid()
    erp = getattr(deal, side)
    real = erp.get_invoice
    with monkeypatch.context() as patched:
        patched.setattr(erp, "get_invoice", lambda b: replace(real(b), outstanding_amount=Money(1)))
        with pytest.raises(UpstreamError) as failed:
            deal.close()

    assert failed.value.retryable is True
    assert deal.view().state is CaseState.PAID_PENDING_POSTING
    assert deal.close().state is CaseState.CLOSED
    assert_both_books(deal, expected(offer.id, payment.payment_id))


@pytest.mark.parametrize("side", ["seller_erp", "buyer_erp"])
def test_entry_rejected_as_invalid_during_closing_escalates(deal, side):
    deal.to_paid()
    pay_elsewhere(getattr(deal, side), OUTSTANDING)

    # The contract fixes the state, not whether this press raises or returns the view.
    with suppress(InvalidRequestError):
        deal.close()

    assert_escalated(deal, links=1)


def test_only_the_buyer_sees_the_payment_link(deal):
    deal.to_link()
    url = deal.link().short_url

    assert deal.view(BUYER).pay_url == url
    assert deal.view(BUYER_AGENT).pay_url == url
    assert deal.view(SELLER).pay_url is None
    assert deal.view(SELLER_AGENT).pay_url is None
    assert deal.view(replace(BUYER, bill_id=OTHER)).pay_url is None


def test_view_of_each_side_follows_each_state(deal):
    def assert_view(state, paid, outstanding, url=None):
        for member, pay_url in ((SELLER, None), (BUYER, url)):
            view = deal.view(member)
            assert (view.state, view.paid, view.outstanding, view.pay_url) == (
                state,
                paid,
                outstanding,
                pay_url,
            )

    pay_elsewhere(deal.buyer_erp)  # outstanding is read from the seller's books
    assert_view(CaseState.OPEN, NOTHING, OUTSTANDING)
    deal.buyer_erp = books(deal.clock)
    deal.restart()
    deal.to_link()
    assert_view(CaseState.LINK_ISSUED, NOTHING, OUTSTANDING, deal.link().short_url)
    deal.pay()
    deal.advance()
    assert_view(CaseState.PAID_PENDING_POSTING, TO_PAY, OUTSTANDING)
    deal.close()
    assert_view(CaseState.CLOSED, TO_PAY, NOTHING)


def test_visible_seq_grows_only_when_a_step_is_saved(deal):
    assert deal.seq() == 0
    deal.agree()
    deal.view()
    assert deal.seq() == 0  # neither agreeing nor looking is a step
    seen = [0]
    for action in (deal.advance, lambda: (deal.pay(), deal.advance()), deal.close):
        action()
        seen.append(deal.seq())
        deal.view()
        assert deal.seq() == seen[-1]

    assert seen == sorted(set(seen))
    assert deal.seq(OTHER) == 0


@pytest.mark.parametrize("statement", ["UPDATE {0} SET {1} = {1}", "DELETE FROM {0}"])
def test_saved_steps_cannot_be_edited_or_deleted(deal, statement):
    deal.to_link()
    with closing(sqlite3.connect(deal.path)) as db:
        tables = [
            name
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            if name != "events" and not name.startswith("sqlite_")
        ]
        assert tables
        for table in tables:
            column = db.execute(f"PRAGMA table_info({table})").fetchone()[1]
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(statement.format(table, column))


def test_progress_survives_a_restart(deal):
    offer = deal.to_link()
    before = deal.view()

    deal.restart()
    assert deal.view() == before
    deal.advance()
    assert deal.razorpay.link_count == 1

    payment = deal.pay()
    deal.advance()
    deal.restart()
    assert (deal.view().state, deal.view().paid) == (CaseState.PAID_PENDING_POSTING, TO_PAY)
    deal.close()
    deal.restart()

    assert deal.view().state is CaseState.CLOSED
    assert_both_books(deal, expected(offer.id, payment.payment_id))


@st.composite
def splits(draw):
    outstanding = draw(st.integers(0, 10**12))
    paid = draw(st.integers(0, outstanding))
    return outstanding, paid, draw(st.integers(0, outstanding - paid))


@settings(max_examples=50, deadline=None)
@given(split=splits())
@example(split=(0, 0, 0))
@example(split=(4_800_000, 3_000_000, 300_000))
@example(split=(4_800_000, 4_800_000, 0))
@example(split=(4_800_000, 0, 4_800_000))
def test_records_always_add_up_to_the_bill(split):
    outstanding, paid, off = split
    to_pay = outstanding - paid - off
    terms = Terms(Money(paid), "UTR-TEST-1", Money(off), "Damaged")
    with TemporaryDirectory() as folder:
        deal = make_deal(folder, Clock(NOW), Money(outstanding))
        deal.to_link(terms)
        assert [sent["amount"] for sent in deal.razorpay.sent] == [to_pay] * (to_pay > 0)
        if to_pay:
            deal.pay()
            deal.advance()

        assert deal.close().state is CaseState.CLOSED

        for erp in (deal.seller_erp, deal.buyer_erp):
            entries = recorded(erp)
            credit = sum(a.paise for kind, a, _ in entries if kind is EntryKind.CREDIT)
            money = sum(a.paise for kind, a, _ in entries if kind is EntryKind.PAYMENT)
            assert (credit, money) == (off, paid + to_pay)
            assert erp.get_invoice(BILL).outstanding_amount == NOTHING


# Settled gaps


@pytest.mark.parametrize(
    ("outstanding", "docstatus"),
    [
        (Money(47_999_99), DocStatus.SUBMITTED),
        (Money(48_000_01), DocStatus.SUBMITTED),
        (OUTSTANDING, DocStatus.DRAFT),
        (OUTSTANDING, DocStatus.CANCELLED),
    ],
)
@pytest.mark.parametrize("terms", [TERMS, NOTHING_LEFT], ids=["to pay", "nothing to pay"])
def test_books_that_differ_escalate_without_a_link(deal, outstanding, docstatus, terms):
    deal.buyer_erp = books(deal.clock, outstanding, docstatus)
    deal.restart()

    deal.to_link(terms)

    assert deal.razorpay.sent == []
    assert_escalated(deal, links=0)


@pytest.mark.parametrize("side", ["seller_erp", "buyer_erp"])
def test_bill_is_checked_again_before_a_retry(deal, side):
    deal.agree()
    deal.razorpay.inject_fault("create_link", Fault.FAIL_BEFORE_APPLY)
    deal.try_advance()
    pay_elsewhere(getattr(deal, side))

    deal.advance()

    assert_escalated(deal, links=0)


@pytest.mark.parametrize("side", ["seller_erp", "buyer_erp"])
def test_bill_is_checked_again_before_a_replacement_link(deal, clock, side):
    deal.to_link()
    pay_elsewhere(getattr(deal, side))
    clock.now += WEEK

    deal.advance()

    assert_escalated(deal, links=1)


@pytest.mark.parametrize("side", ["seller_erp", "buyer_erp"])
def test_erp_timeout_before_the_link_is_not_an_escalation(deal, monkeypatch, side):
    deal.agree()
    with monkeypatch.context() as patched:
        patched.setattr(getattr(deal, side), "get_invoice", raise_timeout)
        deal.try_advance()

    assert deal.view().state is CaseState.OPEN
    assert deal.razorpay.sent == []
    deal.advance()
    assert deal.view().state is CaseState.LINK_ISSUED


def test_razorpay_read_timeout_leaves_the_link_open(deal, monkeypatch):
    deal.to_link()
    deal.pay()
    with monkeypatch.context() as patched:
        patched.setattr(deal.razorpay, "fetch", raise_timeout)
        patched.setattr(deal.razorpay, "fetch_by_reference_id", raise_timeout)
        deal.try_advance()

    assert deal.view().state is CaseState.LINK_ISSUED
    deal.advance()
    assert deal.view().state is CaseState.PAID_PENDING_POSTING
    assert deal.razorpay.link_count == 1


def payment(amount=TO_PAY, *, captured=True, refunded=NOTHING, number=1):
    return LinkPayment(f"pay_test_{number}", amount, captured, refunded)


@pytest.mark.parametrize(
    "payments",
    [
        (),
        (payment(refunded=Money(1)),),
        (payment(refunded=TO_PAY),),
        (payment(captured=False),),
        (payment(), payment(number=2)),
        (payment(Money(10_000_00)), payment(Money(5_000_00), number=2)),
        (payment(Money(14_999_99)),),
        (payment(Money(15_000_01)),),
    ],
    ids=["none", "part refund", "refund", "uncaptured", "twice", "halves", "less", "more"],
)
def test_link_paid_in_an_unexpected_way_escalates(deal, payments):
    deal.to_link()
    deal.razorpay.changes = {"status": LinkStatus.PAID, "payments": payments}

    deal.advance()

    assert_escalated(deal, links=1)
    assert_both_books(deal, [], left=OUTSTANDING)


def test_cancelled_link_escalates(deal):
    deal.to_link()
    deal.razorpay.cancel(deal.link().id)

    deal.advance()

    assert_escalated(deal, links=1)


def test_partially_paid_link_escalates(deal):
    deal.to_link()
    deal.razorpay.changes = {
        "status": LinkStatus.PARTIALLY_PAID,
        "payments": (payment(Money(1)),),
    }

    deal.advance()

    assert_escalated(deal, links=1)


def saved_steps(deal):
    return StepLog(deal.path, clock=deal.clock).read(BILL)


@pytest.mark.parametrize("amount", [Money(14_999_99), Money(15_000_01)])
@pytest.mark.parametrize("stage", ["first link", "nothing to pay", "replacement", "already shown"])
def test_link_of_another_amount_escalates_and_is_not_shown(deal, stage, amount):
    def plant(seq):
        return deal.razorpay.create_link(
            invoice=BILL,
            seq=seq,
            amount=amount,
            customer_name=CUSTOMER,
            expire_by=deal.clock.now + 2 * WEEK,
        )

    planted = None
    if stage == "first link":
        deal.agree()
        planted = plant(1)
    elif stage == "nothing to pay":
        deal.agree(NOTHING_LEFT)
        planted = plant(1)
    elif stage == "replacement":
        deal.to_link()
        planted = plant(2)
        deal.clock.now += WEEK
    else:
        deal.to_link()
        deal.razorpay.changes = {"amount": amount}

    deal.advance()

    assert saved_steps(deal)[-1].body.get("code") == "link_mismatch"
    if planted is not None:
        assert all(step.body.get("url") != planted.short_url for step in saved_steps(deal))
    assert_escalated(deal, links=2 if stage == "replacement" else 1)


def test_link_razorpay_no_longer_finds_escalates(deal, monkeypatch):
    deal.to_link()
    monkeypatch.setattr(deal.razorpay, "fetch_by_reference_id", lambda reference_id: None)

    deal.advance()

    assert saved_steps(deal)[-1].body.get("code") == "link_missing"
    assert_escalated(deal, links=1)


@pytest.mark.parametrize(
    "error",
    [UpstreamTimeoutError("test timeout"), UpstreamError("test failure", retryable=True)],
    ids=["timeout", "retryable"],
)
@pytest.mark.parametrize(
    ("stage", "source", "call"),
    [
        ("agreed", "seller_erp", "get_invoice"),
        ("agreed", "buyer_erp", "get_invoice"),
        ("agreed", "razorpay", "fetch_by_reference_id"),
        ("agreed", "razorpay", "create_link"),
        ("linked", "razorpay", "fetch_by_reference_id"),
        ("expired", "razorpay", "create_link"),
    ],
)
def test_upstream_error_is_raised_and_leaves_the_state(
    deal, monkeypatch, stage, source, call, error
):
    def fail(*args, **kwargs):
        raise error

    deal.agree()
    if stage != "agreed":
        deal.advance()
    if stage == "expired":
        deal.clock.now += WEEK
    state = deal.view().state

    with monkeypatch.context() as patched:
        patched.setattr(getattr(deal, source), call, fail)
        with pytest.raises(UpstreamError) as raised:
            deal.advance()

    assert raised.value is error
    assert deal.view().state is state
    deal.advance()
    assert deal.view().state is CaseState.LINK_ISSUED
    assert deal.razorpay.link_count == (2 if stage == "expired" else 1)


@pytest.mark.parametrize("newer_is_agreed", [True, False])
def test_closing_uses_the_saved_amounts_after_the_current_offer_changes(deal, newer_is_agreed):
    offer = deal.to_link()
    touch(deal, deal.seller_erp)  # lets a new offer replace the agreed one
    if newer_is_agreed:
        assert deal.agree(Terms()).to_pay == OUTSTANDING
    else:
        deal.agreements.offer(SELLER, Terms())

    deal.advance()
    paid = deal.pay()
    deal.advance()
    view = deal.close()

    assert (view.state, view.paid) == (CaseState.CLOSED, TO_PAY)
    assert deal.razorpay.link_count == 1
    assert_both_books(deal, expected(offer.id, paid.payment_id))


def test_advance_on_many_bills_at_once_makes_one_link_each(deal):
    for bill in BILLS:
        deal.agree(bill=bill)

    results = race(len(BILLS), lambda i: deal.advance(BILLS[i]))

    assert results == [None] * len(BILLS)
    assert deal.razorpay.link_count == len(BILLS)
    assert all(deal.link(bill=bill).amount == TO_PAY for bill in BILLS)


def test_advance_twice_at_once_on_one_bill_makes_one_link(deal, monkeypatch):
    deal.agree()
    meet_first(monkeypatch, deal.razorpay, "fetch_by_reference_id")

    results = race(2, lambda _: deal.advance())

    assert results == [None, None]
    assert deal.razorpay.link_count == 1
    assert len(deal.razorpay.sent) == 1
    assert deal.view().state is CaseState.LINK_ISSUED


def test_slow_bill_does_not_hold_up_another(deal, monkeypatch):
    deal.agree()
    deal.agree(bill=OTHER)
    real = deal.razorpay.create_link
    entered, release = threading.Event(), threading.Event()

    def slow(**kwargs):
        if kwargs["invoice"] == BILL:
            entered.set()
            release.wait(timeout=10)
        return real(**kwargs)

    monkeypatch.setattr(deal.razorpay, "create_link", slow)
    first = threading.Thread(target=deal.advance)
    second = threading.Thread(target=deal.advance, args=(OTHER,))
    first.start()
    try:
        assert entered.wait(timeout=10)
        second.start()
        second.join(timeout=5)
        assert not second.is_alive()
        assert deal.link(bill=OTHER) is not None
    finally:
        release.set()
        first.join(timeout=10)


def test_two_presses_at_once_close_once(deal, monkeypatch):
    offer, payment_made = deal.to_paid()
    meet_first(monkeypatch, deal.seller_erp, "record_payment")

    results = race(2, lambda _: deal.close())

    assert [getattr(r, "state", r) for r in results] == [CaseState.CLOSED] * 2
    assert deal.view().state is CaseState.CLOSED
    assert_both_books(deal, expected(offer.id, payment_made.payment_id))
