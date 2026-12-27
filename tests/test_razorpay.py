import threading
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta

import pytest
from conftest import CUSTOMER, NOW, REMAINDER, Clock, NoUtcOffset, make_invoice, race
from conftest import request_link as create

from remit.erp import Principal, StandInErp
from remit.errors import Fault, InvalidRequestError, UpstreamError, UpstreamTimeoutError
from remit.money import Money
from remit.razorpay import LinkPayment, LinkStatus, PaymentLink, SimulatedRazorpay


@pytest.fixture
def razorpay(clock: Clock) -> SimulatedRazorpay:
    return SimulatedRazorpay(clock=clock)


def test_create_link_is_created_with_reference_invoice_and_sequence(razorpay):
    link = create(razorpay)

    assert link.reference_id == "SINV-0001-1"
    assert link.status is LinkStatus.CREATED
    assert link.amount == REMAINDER
    assert link.payments == ()


def test_short_url_is_the_demo_payment_page_of_that_link(razorpay):
    first = create(razorpay, seq=1)
    second = create(razorpay, seq=2)

    assert first.short_url == f"/demo/pay/{first.id}"
    assert second.short_url == f"/demo/pay/{second.id}"
    razorpay.simulate_customer_payment(first.id, first.amount)
    assert razorpay.fetch(first.id).short_url == first.short_url
    assert razorpay.cancel(second.id).short_url == second.short_url


def test_create_request_sends_fixed_flags_and_epoch_expiry(razorpay):
    expire_by = NOW + timedelta(hours=1)

    create(razorpay, expire_by=expire_by)

    sent = razorpay.sent[0]
    assert sent["amount"] == 1_800_000
    assert sent["notify"] == {"sms": False, "email": False}
    assert sent["reminder_enable"] is False
    assert sent["accept_partial"] is False
    assert sent["expire_by"] == int(expire_by.timestamp())


def test_duplicate_reference_is_rejected_and_adds_no_link(razorpay):
    first = create(razorpay)

    with pytest.raises(InvalidRequestError, match="SINV-0001-1 already exists"):
        create(razorpay)

    assert razorpay.fetch_by_reference_id("SINV-0001-1") == first
    assert razorpay.link_count == 1
    assert len(razorpay.sent) == 2


def test_new_sequence_number_creates_a_new_link(razorpay):
    first = create(razorpay, seq=1)
    second = create(razorpay, seq=2)

    assert second.id != first.id
    assert second.reference_id == "SINV-0001-2"
    assert razorpay.link_count == 2


def test_timeout_after_create_is_recovered_by_fetch_not_by_retry(razorpay):
    razorpay.inject_fault("create_link", Fault.TIMEOUT_AFTER_APPLY)

    with pytest.raises(UpstreamTimeoutError) as timed_out:
        create(razorpay)

    assert timed_out.value.retryable is False
    fetched = razorpay.fetch_by_reference_id("SINV-0001-1")
    assert fetched is not None
    assert fetched.status is LinkStatus.CREATED

    with pytest.raises(InvalidRequestError, match="already exists"):
        create(razorpay)

    assert razorpay.fetch_by_reference_id("SINV-0001-1") == fetched
    assert razorpay.link_count == 1


def test_failure_before_create_is_retryable_and_leaves_nothing_behind(razorpay):
    razorpay.inject_fault("create_link", Fault.FAIL_BEFORE_APPLY)

    with pytest.raises(UpstreamError) as failed:
        create(razorpay)

    assert failed.value.retryable is True
    assert razorpay.fetch_by_reference_id("SINV-0001-1") is None
    assert razorpay.link_count == 0
    assert create(razorpay).reference_id == "SINV-0001-1"


@pytest.mark.parametrize("minutes", [-5, 0, 19])
def test_expiry_under_twenty_minutes_ahead_is_rejected(razorpay, minutes):
    with pytest.raises(InvalidRequestError):
        create(razorpay, expire_by=NOW + timedelta(minutes=minutes))

    assert razorpay.sent == []
    assert razorpay.link_count == 0


def test_expiry_exactly_twenty_minutes_ahead_is_accepted(razorpay):
    link = create(razorpay, expire_by=NOW + timedelta(minutes=20))

    assert link.status is LinkStatus.CREATED


def test_naive_expiry_datetime_raises_value_error(razorpay):
    with pytest.raises(ValueError, match="timezone-aware"):
        create(razorpay, expire_by=datetime(2026, 11, 13, 15, 0))

    assert razorpay.link_count == 0
    assert razorpay.sent == []


def test_expiry_with_a_tzinfo_that_gives_no_offset_raises_value_error(razorpay):
    with pytest.raises(ValueError, match="timezone-aware"):
        create(razorpay, expire_by=NOW.replace(tzinfo=NoUtcOffset()))

    assert razorpay.link_count == 0
    assert razorpay.sent == []


@pytest.mark.parametrize("expire_by", ["2026-11-13T15:00", 1, None])
def test_non_datetime_expiry_is_rejected(razorpay, expire_by):
    with pytest.raises(InvalidRequestError, match="expire_by must be a datetime"):
        create(razorpay, expire_by=expire_by)

    assert razorpay.link_count == 0
    assert razorpay.sent == []


def test_naive_clock_raises_value_error():
    razorpay = SimulatedRazorpay(clock=lambda: datetime(2026, 11, 13, 13, 48))

    with pytest.raises(ValueError, match="timezone-aware"):
        create(razorpay)

    assert razorpay.link_count == 0
    assert razorpay.sent == []


def test_twenty_minute_floor_is_checked_on_the_whole_second_that_is_sent():
    razorpay = SimulatedRazorpay(clock=Clock(NOW + timedelta(microseconds=700_000)))

    with pytest.raises(InvalidRequestError):
        create(razorpay, expire_by=NOW + timedelta(seconds=1200, microseconds=900_000))

    assert razorpay.sent == []


def test_sent_expiry_is_the_whole_second_that_passed_the_floor():
    razorpay = SimulatedRazorpay(clock=Clock(NOW + timedelta(microseconds=700_000)))

    create(razorpay, expire_by=NOW + timedelta(seconds=1201, microseconds=900_000))

    assert razorpay.sent[0]["expire_by"] == int(NOW.timestamp()) + 1201


def test_stored_expiry_is_the_same_whole_second_that_is_sent(razorpay):
    link = create(razorpay, expire_by=NOW + timedelta(seconds=1201, microseconds=900_000))

    assert link.expire_by == NOW + timedelta(seconds=1201)
    assert razorpay.sent[0]["expire_by"] == int(link.expire_by.timestamp())


def test_payment_after_the_sent_whole_second_expiry_is_rejected(razorpay, clock):
    link = create(razorpay, expire_by=NOW + timedelta(seconds=1201, microseconds=900_000))
    clock.now = NOW + timedelta(seconds=1201, microseconds=500_000)

    with pytest.raises(InvalidRequestError, match="cannot pay a link in status expired"):
        razorpay.simulate_customer_payment(link.id, REMAINDER)

    assert razorpay.fetch(link.id).status is LinkStatus.EXPIRED
    assert razorpay.fetch(link.id).payments == ()


def test_payment_before_the_sent_whole_second_expiry_is_accepted(razorpay, clock):
    link = create(razorpay, expire_by=NOW + timedelta(seconds=1201, microseconds=900_000))
    clock.now = NOW + timedelta(seconds=1200, microseconds=500_000)

    payment = razorpay.simulate_customer_payment(link.id, REMAINDER)

    assert payment.amount == REMAINDER
    assert razorpay.fetch(link.id).status is LinkStatus.PAID


def test_reference_id_longer_than_forty_characters_is_rejected(razorpay):
    with pytest.raises(InvalidRequestError):
        razorpay.create_link(
            invoice="X" * 40,
            seq=1,
            amount=REMAINDER,
            customer_name=CUSTOMER,
            expire_by=NOW + timedelta(hours=1),
        )


def test_reference_id_of_exactly_forty_characters_is_accepted(razorpay):
    link = razorpay.create_link(
        invoice="X" * 38,
        seq=1,
        amount=REMAINDER,
        customer_name=CUSTOMER,
        expire_by=NOW + timedelta(hours=1),
    )

    assert link.reference_id == "X" * 38 + "-1"
    assert razorpay.link_count == 1


def test_reference_id_of_forty_one_characters_is_rejected(razorpay):
    with pytest.raises(InvalidRequestError, match="longer than 40"):
        razorpay.create_link(
            invoice="X" * 39,
            seq=1,
            amount=REMAINDER,
            customer_name=CUSTOMER,
            expire_by=NOW + timedelta(hours=1),
        )

    assert razorpay.link_count == 0
    assert razorpay.sent == []


def test_zero_amount_link_is_rejected(razorpay):
    with pytest.raises(InvalidRequestError):
        create(razorpay, amount=Money(0))


def test_same_reference_with_different_amount_is_rejected(razorpay):
    create(razorpay)

    with pytest.raises(InvalidRequestError, match="already exists"):
        create(razorpay, amount=Money.from_rupees_str("5000"))

    assert razorpay.link_count == 1


def test_created_link_can_be_cancelled(razorpay):
    link = create(razorpay)

    cancelled = razorpay.cancel(link.id)

    assert cancelled.status is LinkStatus.CANCELLED
    assert razorpay.fetch(link.id).status is LinkStatus.CANCELLED


def test_paid_link_is_terminal_and_cannot_be_cancelled(razorpay):
    link = create(razorpay)
    razorpay.simulate_customer_payment(link.id, REMAINDER)

    with pytest.raises(InvalidRequestError):
        razorpay.cancel(link.id)

    assert razorpay.fetch(link.id).status is LinkStatus.PAID


def test_timeout_after_cancel_then_retry_reports_cancelled(razorpay):
    link = create(razorpay)
    razorpay.inject_fault("cancel", Fault.TIMEOUT_AFTER_APPLY)

    with pytest.raises(UpstreamTimeoutError):
        razorpay.cancel(link.id)

    assert razorpay.cancel(link.id).status is LinkStatus.CANCELLED


def test_cancel_unknown_link_is_rejected(razorpay):
    with pytest.raises(InvalidRequestError):
        razorpay.cancel("plink_sim_9999")


def test_fetch_unknown_link_is_rejected(razorpay):
    with pytest.raises(InvalidRequestError):
        razorpay.fetch("plink_sim_9999")


@pytest.mark.parametrize("link_id", [["plink_sim_0001"], None, 7])
@pytest.mark.parametrize("operation", ["fetch", "cancel", "simulate"])
def test_link_id_that_is_not_a_string_is_rejected_before_any_lookup(razorpay, operation, link_id):
    calls = {
        "fetch": lambda: razorpay.fetch(link_id),
        "cancel": lambda: razorpay.cancel(link_id),
        "simulate": lambda: razorpay.simulate_customer_payment(link_id, REMAINDER),
    }

    with pytest.raises(InvalidRequestError):
        calls[operation]()


def test_racing_create_links_with_one_reference_id_creates_one_link(clock, fast_thread_switching):
    for _ in range(200):
        razorpay = SimulatedRazorpay(clock=clock)

        results = race(16, lambda _, rp=razorpay: create(rp))

        links = [r for r in results if not isinstance(r, Exception)]
        failures = [r for r in results if isinstance(r, Exception)]
        assert len(links) == 1
        assert len(failures) == 15
        assert all(isinstance(f, InvalidRequestError) for f in failures)
        assert razorpay.link_count == 1
        assert razorpay.fetch_by_reference_id("SINV-0001-1") == links[0]


def test_racing_links_for_different_invoices_get_distinct_link_ids(clock, fast_thread_switching):
    for _ in range(25):
        razorpay = SimulatedRazorpay(clock=clock)

        results = race(
            12,
            lambda n, rp=razorpay: rp.create_link(
                invoice=f"SINV-{n:04d}",
                seq=1,
                amount=REMAINDER,
                customer_name=CUSTOMER,
                expire_by=NOW + timedelta(hours=1),
            ),
        )

        assert not [r for r in results if isinstance(r, Exception)]
        assert len({r.id for r in results}) == 12
        assert razorpay.link_count == 12


@pytest.mark.parametrize(
    ("write", "reference_id", "status"),
    [
        (lambda rp, link_id: rp.cancel(link_id), "SINV-0001-1", LinkStatus.CANCELLED),
        (
            lambda rp, link_id: rp.simulate_customer_payment(link_id, REMAINDER),
            "SINV-0001-1",
            LinkStatus.PAID,
        ),
        (lambda rp, _: create(rp, seq=2), "SINV-0001-2", LinkStatus.CREATED),
    ],
    ids=["cancel", "payment", "create"],
)
def test_link_write_waits_for_its_invoice_lock(razorpay, write, reference_id, status):
    link = create(razorpay)
    done = threading.Event()

    def run():
        write(razorpay, link.id)
        done.set()

    with razorpay._invoice_locks.hold("SINV-0001"):
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        assert not done.wait(timeout=0.2)
    assert done.wait(timeout=10)
    thread.join(timeout=10)
    assert razorpay.fetch_by_reference_id(reference_id).status is status


def test_expiry_read_waits_for_its_invoice_lock(razorpay, clock):
    link = create(razorpay)
    clock.now = link.expire_by
    done = threading.Event()
    seen: list[PaymentLink] = []

    def run():
        seen.append(razorpay.fetch(link.id))
        done.set()

    with razorpay._invoice_locks.hold("SINV-0001"):
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        assert not done.wait(timeout=0.2)
    assert done.wait(timeout=10)
    thread.join(timeout=10)
    assert [result.status for result in seen] == [LinkStatus.EXPIRED]


def test_expiry_recheck_keeps_a_link_closed_while_waiting(razorpay, clock, monkeypatch):
    link = create(razorpay)
    clock.now = link.expire_by
    gate_passed = threading.Event()
    gate = razorpay._is_due
    seen: list[PaymentLink] = []

    def passed_gate(current):
        due = gate(current)
        gate_passed.set()
        return due

    monkeypatch.setattr(razorpay, "_is_due", passed_gate)

    def run():
        seen.append(razorpay.fetch(link.id))

    with razorpay._invoice_locks.hold("SINV-0001"):
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        assert gate_passed.wait(timeout=10)
        with razorpay._store_lock:
            razorpay._links[link.id] = replace(link, status=LinkStatus.PAID)
    thread.join(timeout=10)
    assert [result.status for result in seen] == [LinkStatus.PAID]
    assert razorpay._links[link.id].status is LinkStatus.PAID


def test_read_of_a_link_not_yet_due_does_not_wait_for_its_invoice_lock(razorpay):
    link = create(razorpay)
    done = threading.Event()
    seen: list[PaymentLink] = []

    def run():
        seen.append(razorpay.fetch(link.id))
        done.set()

    with razorpay._invoice_locks.hold("SINV-0001"):
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        assert done.wait(timeout=10)
    thread.join(timeout=10)
    assert [result.status for result in seen] == [LinkStatus.CREATED]


def test_payment_cancel_and_expiry_read_on_one_link_end_in_one_outcome(
    clock, fast_thread_switching
):
    expire_by = NOW + timedelta(hours=1)
    for _ in range(200):
        clock.now = NOW
        razorpay = SimulatedRazorpay(clock=clock)
        link = create(razorpay, expire_by=expire_by)

        def attempt(index, rp=razorpay, link_id=link.id):
            if index == 0:
                return rp.simulate_customer_payment(link_id, REMAINDER)
            if index == 1:
                return rp.cancel(link_id)
            clock.now = expire_by
            return rp.fetch(link_id)

        payment, cancel, expiry_read = race(3, attempt)

        assert isinstance(expiry_read, PaymentLink)
        for outcome in (payment, cancel):
            if isinstance(outcome, Exception):
                assert isinstance(outcome, InvalidRequestError)
        paid = isinstance(payment, LinkPayment)
        cancelled = isinstance(cancel, PaymentLink)
        assert not (paid and cancelled)
        final = razorpay.fetch(link.id)
        if paid:
            assert final.status is LinkStatus.PAID
            assert final.payments == (payment,)
        elif cancelled:
            assert final.status is LinkStatus.CANCELLED
            assert final.payments == ()
        else:
            # Neither write won, so expiry did: both rejections must say the link is expired.
            assert "expired" in str(payment)
            assert "expired" in str(cancel)
            assert final.status is LinkStatus.EXPIRED
            assert final.payments == ()


def test_customer_payment_marks_link_paid_with_a_captured_payment(razorpay):
    link = create(razorpay)

    payment = razorpay.simulate_customer_payment(link.id, REMAINDER)

    assert payment.captured is True
    assert payment.amount == REMAINDER
    assert payment.amount_refunded == Money(0)
    fetched = razorpay.fetch(link.id)
    assert fetched.status is LinkStatus.PAID
    assert fetched.payments == (payment,)


@pytest.mark.parametrize("paise", [1_799_999, 1_800_001])
def test_payment_that_differs_from_link_amount_is_rejected(razorpay, paise):
    link = create(razorpay)

    with pytest.raises(InvalidRequestError):
        razorpay.simulate_customer_payment(link.id, Money(paise))

    assert razorpay.fetch(link.id).status is LinkStatus.CREATED


@pytest.mark.parametrize("amount", [18000.0, 18000])
def test_non_money_payment_is_rejected_before_the_equality_check(razorpay, amount):
    link = create(razorpay)

    with pytest.raises(InvalidRequestError, match="amount must be Money"):
        razorpay.simulate_customer_payment(link.id, amount)

    assert razorpay.fetch(link.id).status is LinkStatus.CREATED


@pytest.mark.parametrize("amount", [18000.0, 18000])
def test_non_money_payment_on_a_paid_link_reports_the_type_error(razorpay, amount):
    link = create(razorpay)
    razorpay.simulate_customer_payment(link.id, REMAINDER)

    with pytest.raises(InvalidRequestError, match="amount must be Money"):
        razorpay.simulate_customer_payment(link.id, amount)

    fetched = razorpay.fetch(link.id)
    assert fetched.status is LinkStatus.PAID
    assert len(fetched.payments) == 1


def test_payment_on_cancelled_link_is_rejected(razorpay):
    link = create(razorpay)
    razorpay.cancel(link.id)

    with pytest.raises(InvalidRequestError):
        razorpay.simulate_customer_payment(link.id, REMAINDER)


def test_payment_after_expire_by_is_rejected_and_marks_link_expired(razorpay, clock):
    link = create(razorpay)
    clock.now = NOW + timedelta(hours=1, seconds=1)

    with pytest.raises(InvalidRequestError):
        razorpay.simulate_customer_payment(link.id, REMAINDER)

    assert razorpay.fetch(link.id).status is LinkStatus.EXPIRED


def test_payment_exactly_at_expire_by_is_rejected_and_marks_link_expired(razorpay, clock):
    link = create(razorpay)
    clock.now = NOW + timedelta(hours=1)

    with pytest.raises(InvalidRequestError):
        razorpay.simulate_customer_payment(link.id, REMAINDER)

    assert razorpay.fetch(link.id).status is LinkStatus.EXPIRED


def test_paid_link_stays_paid_after_expire_by(razorpay, clock):
    link = create(razorpay)
    razorpay.simulate_customer_payment(link.id, REMAINDER)
    clock.now = NOW + timedelta(hours=2)

    with pytest.raises(InvalidRequestError):
        razorpay.simulate_customer_payment(link.id, REMAINDER)

    assert razorpay.fetch(link.id).status is LinkStatus.PAID


def test_cancelled_link_stays_cancelled_after_expire_by(razorpay, clock):
    link = create(razorpay)
    razorpay.cancel(link.id)
    clock.now = NOW + timedelta(hours=2)

    with pytest.raises(InvalidRequestError):
        razorpay.simulate_customer_payment(link.id, REMAINDER)

    assert razorpay.fetch(link.id).status is LinkStatus.CANCELLED


def test_fetch_after_expire_by_without_payment_reports_expired(razorpay, clock):
    link = create(razorpay)
    clock.now = NOW + timedelta(hours=1)

    assert razorpay.fetch(link.id).status is LinkStatus.EXPIRED


def test_fetch_by_reference_id_after_expire_by_reports_expired(razorpay, clock):
    create(razorpay)
    clock.now = NOW + timedelta(hours=1)

    found = razorpay.fetch_by_reference_id("SINV-0001-1")

    assert found is not None
    assert found.status is LinkStatus.EXPIRED


def test_cancel_after_expire_by_is_rejected_and_link_stays_expired(razorpay, clock):
    link = create(razorpay)
    clock.now = NOW + timedelta(hours=1)

    with pytest.raises(InvalidRequestError, match="cannot cancel"):
        razorpay.cancel(link.id)

    assert razorpay.fetch(link.id).status is LinkStatus.EXPIRED


@pytest.mark.parametrize(("seconds", "status"), [(-1, LinkStatus.CREATED), (0, LinkStatus.EXPIRED)])
def test_link_is_expired_exactly_at_expire_by_and_open_one_second_before(
    razorpay, clock, seconds, status
):
    link = create(razorpay)
    clock.now = link.expire_by + timedelta(seconds=seconds)

    assert razorpay.fetch(link.id).status is status


def test_link_and_payment_records_are_frozen(razorpay):
    link = create(razorpay)
    payment = razorpay.simulate_customer_payment(link.id, REMAINDER)

    with pytest.raises(FrozenInstanceError):
        link.status = LinkStatus.CANCELLED
    with pytest.raises(FrozenInstanceError):
        payment.captured = False


def test_two_razorpay_payments_post_to_erp_as_separate_entries(razorpay, clock):
    erp = StandInErp(
        clock=clock,
        invoices=[
            make_invoice("SINV-0001", Money.from_rupees_str("48000")),
            make_invoice("SINV-0002", Money.from_rupees_str("10000")),
        ],
    )
    first_link = create(razorpay)
    second_link = razorpay.create_link(
        invoice="SINV-0002",
        seq=1,
        amount=Money.from_rupees_str("10000"),
        customer_name=CUSTOMER,
        expire_by=NOW + timedelta(hours=1),
    )
    first = razorpay.simulate_customer_payment(first_link.id, REMAINDER)
    second = razorpay.simulate_customer_payment(second_link.id, Money.from_rupees_str("10000"))

    first_entry = erp.record_payment(
        Principal.AGENT_POSTER,
        invoice_id="SINV-0001",
        amount=first.amount,
        reference_no=first.payment_id,
    )
    second_entry = erp.record_payment(
        Principal.AGENT_POSTER,
        invoice_id="SINV-0002",
        amount=second.amount,
        reference_no=second.payment_id,
    )

    assert first_entry.reference_no != second_entry.reference_no
    assert first_entry.name != second_entry.name
    assert erp.get_invoice("SINV-0001").outstanding_amount == Money.from_rupees_str("30000")
    assert erp.get_invoice("SINV-0002").outstanding_amount == Money(0)


def test_same_reference_with_different_customer_name_is_rejected(razorpay):
    create(razorpay)

    with pytest.raises(InvalidRequestError, match="already exists"):
        razorpay.create_link(
            invoice="SINV-0001",
            seq=1,
            amount=REMAINDER,
            customer_name="Other Test Traders",
            expire_by=NOW + timedelta(hours=1),
        )

    assert razorpay.link_count == 1


def test_duplicate_of_a_cancelled_link_is_rejected(razorpay):
    link = create(razorpay)
    razorpay.cancel(link.id)

    with pytest.raises(InvalidRequestError, match="already exists"):
        create(razorpay)

    assert razorpay.fetch(link.id).status is LinkStatus.CANCELLED
    assert razorpay.link_count == 1


def test_duplicate_of_a_paid_link_is_rejected(razorpay):
    link = create(razorpay)
    razorpay.simulate_customer_payment(link.id, REMAINDER)

    with pytest.raises(InvalidRequestError, match="already exists"):
        create(razorpay)

    assert razorpay.fetch(link.id).status is LinkStatus.PAID
    assert razorpay.link_count == 1


def test_duplicate_with_a_different_expiry_is_rejected(razorpay):
    create(razorpay, expire_by=NOW + timedelta(hours=1))

    with pytest.raises(InvalidRequestError, match="already exists"):
        create(razorpay, expire_by=NOW + timedelta(hours=2))

    assert razorpay.link_count == 1


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        (Fault.FAIL_BEFORE_APPLY, UpstreamError),
        (Fault.TIMEOUT_AFTER_APPLY, InvalidRequestError),
    ],
)
def test_armed_fault_fires_on_duplicate_and_is_consumed(razorpay, fault, error):
    link = create(razorpay)
    razorpay.inject_fault("create_link", fault)

    with pytest.raises(error):
        create(razorpay)

    assert create(razorpay, seq=2).id != link.id
    assert razorpay.link_count == 2


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        (Fault.FAIL_BEFORE_APPLY, UpstreamError),
        (Fault.TIMEOUT_AFTER_APPLY, InvalidRequestError),
    ],
)
def test_armed_fault_fires_on_validation_rejection_and_is_consumed(razorpay, fault, error):
    razorpay.inject_fault("create_link", fault)

    with pytest.raises(error):
        create(razorpay, expire_by=NOW + timedelta(minutes=5))

    assert create(razorpay).reference_id == "SINV-0001-1"
    assert razorpay.link_count == 1


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        (Fault.FAIL_BEFORE_APPLY, UpstreamError),
        (Fault.TIMEOUT_AFTER_APPLY, InvalidRequestError),
    ],
)
def test_armed_fault_fires_on_terms_conflict_and_is_consumed(razorpay, fault, error):
    create(razorpay)
    razorpay.inject_fault("create_link", fault)

    with pytest.raises(error):
        create(razorpay, amount=Money.from_rupees_str("5000"))

    assert create(razorpay, seq=2).reference_id == "SINV-0001-2"
    assert razorpay.link_count == 2


def test_armed_cancel_fault_fires_on_a_no_op_cancel_and_is_consumed(razorpay):
    link = create(razorpay)
    razorpay.cancel(link.id)
    razorpay.inject_fault("cancel", Fault.TIMEOUT_AFTER_APPLY)

    with pytest.raises(UpstreamTimeoutError):
        razorpay.cancel(link.id)

    other = create(razorpay, seq=2)
    assert razorpay.cancel(other.id).status is LinkStatus.CANCELLED


@pytest.mark.parametrize("seq", [0, -1])
def test_sequence_below_one_is_rejected(razorpay, seq):
    with pytest.raises(InvalidRequestError):
        create(razorpay, seq=seq)

    assert razorpay.link_count == 0


@pytest.mark.parametrize("invoice", ["", "   ", None, 7])
def test_blank_or_non_string_invoice_is_rejected(razorpay, invoice):
    with pytest.raises(InvalidRequestError):
        razorpay.create_link(
            invoice=invoice,
            seq=1,
            amount=REMAINDER,
            customer_name=CUSTOMER,
            expire_by=NOW + timedelta(hours=1),
        )

    assert razorpay.link_count == 0
    assert razorpay.sent == []


@pytest.mark.parametrize("customer_name", [None, "", "   "])
def test_blank_or_missing_customer_name_is_rejected(razorpay, customer_name):
    with pytest.raises(InvalidRequestError, match="customer_name must be a non-blank string"):
        razorpay.create_link(
            invoice="SINV-0001",
            seq=1,
            amount=REMAINDER,
            customer_name=customer_name,
            expire_by=NOW + timedelta(hours=1),
        )

    assert razorpay.link_count == 0
    assert razorpay.sent == []


@pytest.mark.parametrize("amount", [18000.0, 18000])
def test_non_money_amount_is_rejected_before_any_send(razorpay, amount):
    with pytest.raises(InvalidRequestError, match="amount must be Money"):
        create(razorpay, amount=amount)

    assert razorpay.link_count == 0
    assert razorpay.sent == []


@pytest.mark.parametrize("reference_id", ["", "   ", None])
def test_fetch_by_blank_or_missing_reference_id_is_rejected(razorpay, reference_id):
    with pytest.raises(InvalidRequestError):
        razorpay.fetch_by_reference_id(reference_id)


def test_unknown_razorpay_operation_cannot_be_faulted(razorpay):
    with pytest.raises(InvalidRequestError):
        razorpay.inject_fault("fetch", Fault.FAIL_BEFORE_APPLY)


def test_fault_must_be_a_fault_member(razorpay):
    with pytest.raises(InvalidRequestError):
        razorpay.inject_fault("create_link", "fail_before_apply")


@pytest.mark.parametrize("seq", [True, 1.0, 1.5, "1", None])
def test_sequence_that_is_not_an_integer_is_rejected(razorpay, seq):
    with pytest.raises(InvalidRequestError):
        create(razorpay, seq=seq)

    assert razorpay.link_count == 0
    assert razorpay.sent == []
