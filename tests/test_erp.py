import threading
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta

import pytest
from conftest import NOW, REMAINDER, Clock, NoUtcOffset, make_invoice, race

from remit.erp import DocStatus, EntryKind, PaymentEntry, Principal, StandInErp
from remit.errors import (
    Fault,
    InvalidRequestError,
    PermissionDeniedError,
    UpstreamError,
    UpstreamTimeoutError,
)
from remit.money import Money

INVOICE_TOTAL = Money.from_rupees_str("48000")
PRIOR_PAYMENT = Money.from_rupees_str("30000")


def make_erp(clock: Clock) -> StandInErp:
    return StandInErp(
        clock=clock,
        invoices=[
            make_invoice("SINV-0001", INVOICE_TOTAL),
            make_invoice("SINV-0002", Money.from_rupees_str("10000")),
        ],
    )


@pytest.fixture
def erp(clock: Clock) -> StandInErp:
    return make_erp(clock)


def pay(erp, *, reference_no="pay_A", invoice_id="SINV-0001", amount=PRIOR_PAYMENT):
    return erp.record_payment(
        Principal.AGENT_POSTER,
        invoice_id=invoice_id,
        amount=amount,
        reference_no=reference_no,
    )


def pay_second_invoice(erp):
    return pay(
        erp, reference_no="pay_B", invoice_id="SINV-0002", amount=Money.from_rupees_str("1000")
    )


def test_invoice_read_returns_outstanding_docstatus_and_modified(erp):
    invoice = erp.get_invoice("SINV-0001")

    assert invoice.outstanding_amount == INVOICE_TOTAL
    assert invoice.docstatus == 1
    assert invoice.modified == NOW


def test_unknown_invoice_read_is_rejected(erp):
    with pytest.raises(InvalidRequestError):
        erp.get_invoice("SINV-9999")


def test_primary_contact_is_a_synthetic_example_test_address(erp):
    contact = erp.get_primary_contact("SINV-0001")

    assert contact.email.endswith("@example.test")


def test_prior_payment_leaves_eighteen_thousand_outstanding(erp):
    pay(erp)

    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_reader_principal_cannot_record_a_payment(erp):
    with pytest.raises(PermissionDeniedError):
        erp.record_payment(
            Principal.AGENT_READER,
            invoice_id="SINV-0001",
            amount=PRIOR_PAYMENT,
            reference_no="pay_A",
        )

    assert erp.list_payment_entries("pay_A") == []
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


def test_poster_payment_reduces_outstanding_and_bumps_modified(clock, erp):
    clock.now = NOW + timedelta(minutes=5)

    entry = pay(erp)

    assert entry.invoice_id == "SINV-0001"
    assert entry.amount == PRIOR_PAYMENT
    assert entry.reference_no == "pay_A"
    assert entry.docstatus == 1
    invoice = erp.get_invoice("SINV-0001")
    assert invoice.outstanding_amount == REMAINDER
    assert invoice.modified == clock.now


def test_retry_with_same_reference_no_posts_once(erp):
    first = pay(erp)
    second = pay(erp)

    assert second.name == first.name
    assert len(erp.list_payment_entries("pay_A")) == 1
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_timeout_after_post_then_retry_posts_once(erp):
    erp.inject_fault("record_payment", Fault.TIMEOUT_AFTER_APPLY)

    with pytest.raises(UpstreamTimeoutError) as timed_out:
        pay(erp)

    assert timed_out.value.retryable is False
    assert len(erp.list_payment_entries("pay_A")) == 1
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER

    retried = pay(erp)

    assert retried.name == erp.list_payment_entries("pay_A")[0].name
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_failure_before_post_is_retryable_and_posts_nothing(erp):
    erp.inject_fault("record_payment", Fault.FAIL_BEFORE_APPLY)

    with pytest.raises(UpstreamError) as failed:
        pay(erp)

    assert failed.value.retryable is True
    assert erp.list_payment_entries("pay_A") == []
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL
    assert pay(erp).reference_no == "pay_A"


def test_payment_above_outstanding_is_rejected(erp):
    with pytest.raises(InvalidRequestError):
        pay(erp, amount=Money(4_800_001))

    assert erp.list_payment_entries("pay_A") == []
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


def test_zero_payment_is_rejected(erp):
    with pytest.raises(InvalidRequestError):
        pay(erp, amount=Money(0))


@pytest.mark.parametrize("reference_no", ["", "   ", None])
def test_blank_or_missing_reference_no_is_rejected_before_any_write(erp, reference_no):
    with pytest.raises(InvalidRequestError):
        pay(erp, reference_no=reference_no)
    with pytest.raises(InvalidRequestError):
        pay(erp, reference_no=reference_no, invoice_id="SINV-0002", amount=Money(100_000))

    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL
    assert erp.get_invoice("SINV-0002").outstanding_amount == Money(1_000_000)
    assert pay(erp).name == "PE-0001"


@pytest.mark.parametrize("invoice_id", ["", "   ", None])
def test_blank_or_missing_invoice_id_is_rejected_before_any_write(erp, invoice_id):
    with pytest.raises(InvalidRequestError):
        pay(erp, invoice_id=invoice_id)

    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL
    assert pay(erp).name == "PE-0001"


@pytest.mark.parametrize("reference_no", ["", "   ", None])
def test_list_rejects_blank_or_missing_reference_no(erp, reference_no):
    with pytest.raises(InvalidRequestError):
        erp.list_payment_entries(reference_no)


@pytest.mark.parametrize("amount", [18000.0, 18000])
def test_non_money_amount_is_rejected_before_any_write(erp, amount):
    with pytest.raises(InvalidRequestError, match="amount must be Money"):
        pay(erp, amount=amount)

    assert erp.list_payment_entries("pay_A") == []
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


def test_replay_matches_reference_no_by_value_not_identity(erp):
    first = pay(erp, reference_no="pay_x")
    runtime_key = "".join(["pay_", "x"])
    assert runtime_key == first.reference_no
    assert runtime_key is not first.reference_no

    replay = pay(erp, reference_no=runtime_key)

    assert replay.name == first.name
    assert len(erp.list_payment_entries(runtime_key)) == 1
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_naive_clock_on_record_raises_and_writes_nothing(clock, erp):
    clock.now = datetime(2026, 11, 13, 13, 48)

    with pytest.raises(ValueError, match="timezone-aware"):
        pay(erp)

    assert erp.list_payment_entries("pay_A") == []
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


def test_naive_clock_on_cancel_raises_and_keeps_entry_live(clock, erp):
    entry = pay(erp)
    clock.now = datetime(2026, 11, 13, 13, 58)

    with pytest.raises(ValueError, match="timezone-aware"):
        erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)

    assert erp.list_payment_entries("pay_A")[0].docstatus == 1
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_duplicate_invoice_id_is_rejected_at_construction():
    with pytest.raises(ValueError, match="duplicate invoice id SINV-0001"):
        StandInErp(
            clock=Clock(NOW),
            invoices=[
                make_invoice("SINV-0001", INVOICE_TOTAL),
                make_invoice("SINV-0001", REMAINDER),
            ],
        )


def test_non_invoice_item_is_rejected_at_construction():
    with pytest.raises(TypeError, match="invoices must contain Invoice instances"):
        StandInErp(
            clock=Clock(NOW),
            invoices=[make_invoice("SINV-0001", INVOICE_TOTAL), "SINV-0002"],
        )


def test_failure_before_cancel_is_retryable_and_cancels_nothing(erp):
    entry = pay(erp)
    erp.inject_fault("cancel_payment_entry", Fault.FAIL_BEFORE_APPLY)

    with pytest.raises(UpstreamError) as failed:
        erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)

    assert failed.value.retryable is True
    assert erp.list_payment_entries("pay_A")[0].docstatus == 1
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER
    assert erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name).docstatus == 2
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


def test_timeout_after_cancel_then_retry_is_rejected_and_restores_outstanding_once(erp):
    entry = pay(erp)
    erp.inject_fault("cancel_payment_entry", Fault.TIMEOUT_AFTER_APPLY)

    with pytest.raises(UpstreamTimeoutError) as timed_out:
        erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)

    assert timed_out.value.retryable is False
    assert erp.list_payment_entries("pay_A") == []
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL

    with pytest.raises(InvalidRequestError, match="not live"):
        erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)

    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


def test_payment_to_unknown_invoice_is_rejected(erp):
    with pytest.raises(InvalidRequestError):
        pay(erp, invoice_id="SINV-9999")


def test_reference_no_reused_with_different_amount_is_rejected(erp):
    pay(erp)

    with pytest.raises(InvalidRequestError):
        pay(erp, amount=REMAINDER)

    assert len(erp.list_payment_entries("pay_A")) == 1


def test_reference_no_reused_for_another_invoice_is_rejected(erp):
    pay(erp)

    with pytest.raises(InvalidRequestError):
        pay(erp, invoice_id="SINV-0002")


def test_list_matches_reference_no_and_skips_cancelled_entries(erp):
    pay(erp, reference_no="pay_A")
    pay_second_invoice(erp)
    assert [e.reference_no for e in erp.list_payment_entries("pay_A")] == ["pay_A"]

    erp.cancel_payment_entry(Principal.AGENT_POSTER, erp.list_payment_entries("pay_A")[0].name)

    assert erp.list_payment_entries("pay_A") == []
    reposted = pay(erp)
    assert reposted.docstatus == 1
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_cancelling_a_payment_entry_restores_outstanding(erp):
    entry = pay(erp)

    cancelled = erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)

    assert cancelled.docstatus == 2
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


@pytest.mark.parametrize("cancel_twice", [False, True])
def test_cancelling_unknown_or_already_cancelled_entry_is_rejected(erp, cancel_twice):
    if cancel_twice:
        entry = pay(erp)
        erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)
        name = entry.name
    else:
        name = "PE-9999"

    with pytest.raises(InvalidRequestError):
        erp.cancel_payment_entry(Principal.AGENT_POSTER, name)


def test_reader_cannot_cancel_a_payment_entry(erp):
    entry = pay(erp)

    with pytest.raises(PermissionDeniedError):
        erp.cancel_payment_entry(Principal.AGENT_READER, entry.name)
    with pytest.raises(PermissionDeniedError):
        erp.cancel_payment_entry(Principal.AGENT_READER, "PE-9999")

    assert erp.list_payment_entries("pay_A")[0].docstatus == 1
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_cancel_bumps_modified(clock, erp):
    entry = pay(erp)
    clock.now = NOW + timedelta(minutes=10)

    erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)

    assert erp.get_invoice("SINV-0001").modified == clock.now


@pytest.mark.parametrize(
    ("fault", "error", "retryable"),
    [
        (Fault.FAIL_BEFORE_APPLY, UpstreamError, True),
        (Fault.TIMEOUT_AFTER_APPLY, UpstreamTimeoutError, False),
    ],
)
def test_armed_fault_fires_on_replay_and_is_consumed(erp, fault, error, retryable):
    pay(erp)
    erp.inject_fault("record_payment", fault)

    with pytest.raises(error) as fired:
        pay(erp)

    assert fired.value.retryable is retryable
    other = pay_second_invoice(erp)
    assert other.docstatus == 1
    assert erp.get_invoice("SINV-0002").outstanding_amount == Money.from_rupees_str("9000")


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        (Fault.FAIL_BEFORE_APPLY, UpstreamError),
        (Fault.TIMEOUT_AFTER_APPLY, PermissionDeniedError),
    ],
)
def test_armed_fault_fires_on_permission_denial_and_is_consumed(erp, fault, error):
    erp.inject_fault("record_payment", fault)

    with pytest.raises(error):
        erp.record_payment(
            Principal.AGENT_READER,
            invoice_id="SINV-0001",
            amount=PRIOR_PAYMENT,
            reference_no="pay_A",
        )

    other = pay_second_invoice(erp)
    assert other.docstatus == 1
    assert erp.list_payment_entries("pay_A") == []


@pytest.mark.parametrize(
    ("fault", "error"),
    [
        (Fault.FAIL_BEFORE_APPLY, UpstreamError),
        (Fault.TIMEOUT_AFTER_APPLY, InvalidRequestError),
    ],
)
def test_armed_fault_fires_on_terms_conflict_and_is_consumed(erp, fault, error):
    pay(erp)
    erp.inject_fault("record_payment", fault)

    with pytest.raises(error):
        pay(erp, amount=REMAINDER)

    other = pay_second_invoice(erp)
    assert other.docstatus == 1
    assert len(erp.list_payment_entries("pay_A")) == 1


def test_unknown_erp_operation_cannot_be_faulted(erp):
    with pytest.raises(InvalidRequestError):
        erp.inject_fault("delete_invoice", Fault.FAIL_BEFORE_APPLY)


def test_fault_must_be_a_fault_member(erp):
    with pytest.raises(InvalidRequestError):
        erp.inject_fault("record_payment", "fail_before_apply")


def test_cancel_with_a_plain_string_principal_is_denied(erp):
    entry = pay(erp)

    with pytest.raises(PermissionDeniedError):
        erp.cancel_payment_entry("agent_poster", entry.name)

    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


@pytest.mark.parametrize("docstatus", [0, 2])
def test_payment_to_an_invoice_that_is_not_submitted_is_rejected(docstatus):
    erp = StandInErp(
        clock=Clock(NOW),
        invoices=[make_invoice("SINV-0001", INVOICE_TOTAL, docstatus)],
    )

    with pytest.raises(InvalidRequestError, match="not submitted"):
        pay(erp)

    assert erp.list_payment_entries("pay_A") == []
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


def test_invoice_contact_and_payment_entry_records_are_frozen(erp):
    invoice = erp.get_invoice("SINV-0001")
    contact = erp.get_primary_contact("SINV-0001")
    entry = pay(erp)

    with pytest.raises(FrozenInstanceError):
        invoice.docstatus = 2
    with pytest.raises(FrozenInstanceError):
        contact.email = "other@example.test"
    with pytest.raises(FrozenInstanceError):
        entry.docstatus = 2


def test_fault_armed_for_record_payment_leaves_other_operations_untouched(erp):
    earlier = pay_second_invoice(erp)
    erp.inject_fault("record_payment", Fault.FAIL_BEFORE_APPLY)

    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL
    assert erp.get_primary_contact("SINV-0001").email == "accounts@example.test"
    assert erp.list_payment_entries("pay_B") == [earlier]
    assert erp.cancel_payment_entry(Principal.AGENT_POSTER, earlier.name).docstatus == 2

    with pytest.raises(UpstreamError):
        pay(erp)


@pytest.mark.parametrize("bad", [["SINV-0001"], None, 7])
def test_non_string_invoice_id_is_rejected_on_reads(erp, bad):
    with pytest.raises(InvalidRequestError, match="invoice_id must be a non-blank string"):
        erp.get_invoice(bad)
    with pytest.raises(InvalidRequestError, match="invoice_id must be a non-blank string"):
        erp.get_primary_contact(bad)


@pytest.mark.parametrize("bad", [["PE-0001"], None, 7])
def test_non_string_entry_name_is_rejected_before_any_write(erp, bad):
    pay(erp)

    with pytest.raises(InvalidRequestError, match="name must be a non-blank string"):
        erp.cancel_payment_entry(Principal.AGENT_POSTER, bad)

    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


@pytest.mark.parametrize("outstanding", [18000.0, 18000, None])
def test_non_money_outstanding_is_rejected_at_construction(outstanding):
    invoice = replace(make_invoice("SINV-0001", INVOICE_TOTAL), outstanding_amount=outstanding)

    with pytest.raises(TypeError, match="outstanding_amount must be Money"):
        StandInErp(clock=Clock(NOW), invoices=[invoice])


@pytest.mark.parametrize(
    "modified", [datetime(2026, 11, 13, 13, 48), NOW.replace(tzinfo=NoUtcOffset())]
)
def test_invoice_modified_must_be_timezone_aware(modified):
    with pytest.raises(ValueError, match="modified must be timezone-aware"):
        replace(make_invoice("SINV-0001", INVOICE_TOTAL), modified=modified)


def test_invoice_modified_must_be_a_datetime():
    with pytest.raises(TypeError, match="modified must be a datetime"):
        replace(make_invoice("SINV-0001", INVOICE_TOTAL), modified="2026-11-13T13:48:00+05:30")


@pytest.mark.parametrize("docstatus", [3, -1, "1", None])
def test_unknown_docstatus_is_rejected_at_construction(docstatus):
    with pytest.raises(ValueError, match="invalid docstatus for invoice SINV-0001"):
        StandInErp(
            clock=Clock(NOW),
            invoices=[make_invoice("SINV-0001", INVOICE_TOTAL, docstatus)],
        )


@pytest.mark.parametrize("docstatus", [True, 1.0])
def test_bool_or_float_docstatus_is_rejected_at_construction(docstatus):
    with pytest.raises(ValueError, match="invalid docstatus for invoice SINV-0001"):
        StandInErp(
            clock=Clock(NOW),
            invoices=[make_invoice("SINV-0001", INVOICE_TOTAL, docstatus)],
        )


def test_bare_int_docstatus_is_stored_as_a_docstatus_member():
    invoice = make_invoice("SINV-0001", INVOICE_TOTAL, 1)

    assert isinstance(invoice.docstatus, DocStatus)
    assert invoice.docstatus is DocStatus.SUBMITTED


@pytest.mark.parametrize("invoice_id", ["", "   ", None, ["x"]])
def test_blank_or_non_string_invoice_id_is_rejected_at_construction(invoice_id):
    with pytest.raises(InvalidRequestError, match=r"invoice\.id must be a non-blank string"):
        StandInErp(clock=Clock(NOW), invoices=[make_invoice(invoice_id, INVOICE_TOTAL)])


def test_racing_record_payment_with_one_reference_posts_one_entry(clock, fast_thread_switching):
    for _ in range(200):
        erp = make_erp(clock)

        results = race(16, lambda _, erp=erp: pay(erp))

        assert not [r for r in results if isinstance(r, Exception)]
        assert len({r.name for r in results}) == 1
        assert len(erp.list_payment_entries("pay_A")) == 1
        assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_racing_one_reference_across_two_invoices_posts_one_entry(clock, fast_thread_switching):
    amount = Money.from_rupees_str("1000")
    for _ in range(200):
        erp = make_erp(clock)

        results = race(
            2,
            lambda index, erp=erp: erp.record_payment(
                Principal.AGENT_POSTER,
                invoice_id=("SINV-0001", "SINV-0002")[index],
                amount=amount,
                reference_no="pay_X",
            ),
        )

        posted = [r for r in results if isinstance(r, PaymentEntry)]
        refused = [r for r in results if isinstance(r, InvalidRequestError)]
        assert len(posted) == 1
        assert len(refused) == 1
        assert len(erp.list_payment_entries("pay_X")) == 1
        total_outstanding = (
            erp.get_invoice("SINV-0001").outstanding_amount
            + erp.get_invoice("SINV-0002").outstanding_amount
        )
        assert total_outstanding == INVOICE_TOTAL + Money.from_rupees_str("10000") - amount


def test_racing_posts_to_different_invoices_get_distinct_entry_names(clock, fast_thread_switching):
    erp = StandInErp(
        clock=clock,
        invoices=[make_invoice(f"SINV-{n:04d}", Money.from_rupees_str("1000")) for n in range(12)],
    )

    results = race(
        12,
        lambda n: erp.record_payment(
            Principal.AGENT_POSTER,
            invoice_id=f"SINV-{n:04d}",
            amount=Money.from_rupees_str("1000"),
            reference_no=f"pay_{n}",
        ),
    )

    assert not [r for r in results if isinstance(r, Exception)]
    assert len({r.name for r in results}) == 12
    assert [erp.get_invoice(f"SINV-{n:04d}").outstanding_amount for n in range(12)] == [
        Money(0)
    ] * 12


def test_racing_cancels_of_one_entry_restore_outstanding_once(erp, fast_thread_switching):
    entry = pay(erp)

    results = race(8, lambda _: erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name))

    successes = [r for r in results if isinstance(r, PaymentEntry)]
    failures = [r for r in results if isinstance(r, Exception)]
    assert len(successes) == 1
    assert len(failures) == 7
    assert all(isinstance(f, InvalidRequestError) for f in failures)
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


@pytest.mark.parametrize("action", ["record", "cancel"])
def test_snapshot_taken_during_an_outstanding_write_waits_for_the_whole_write(
    erp, monkeypatch, action
):
    live = pay(erp) if action == "cancel" else None
    write_outstanding = erp._set_outstanding
    readers: list[threading.Thread] = []
    snapshots: list[tuple] = []
    blocked: list[bool] = []
    errors: list[Exception] = []

    def read() -> None:
        try:
            snapshots.append(erp.invoice_snapshot("SINV-0001"))
        except Exception as exc:
            errors.append(exc)

    def write_then_read(invoice, outstanding) -> None:
        write_outstanding(invoice, outstanding)
        reader = threading.Thread(target=read)
        reader.start()
        reader.join(timeout=0.2)
        blocked.append(reader.is_alive())
        readers.append(reader)

    monkeypatch.setattr(erp, "_set_outstanding", write_then_read)
    if live is None:
        pay(erp)
    else:
        erp.cancel_payment_entry(Principal.AGENT_POSTER, live.name)

    assert blocked == [True]
    for reader in readers:
        reader.join(timeout=10)
        assert not reader.is_alive()
    assert not errors
    assert len(snapshots) == 1
    invoice, entries = snapshots[0]
    live_total = sum((e.amount for e in entries), Money(0))
    assert invoice.outstanding_amount + live_total == INVOICE_TOTAL


def test_snapshots_keep_outstanding_and_live_entries_in_step_under_churn(
    erp, fast_thread_switching
):
    checked: list[bool] = []
    stop = threading.Event()

    def check_until_stopped() -> None:
        while not stop.is_set():
            invoice, entries = erp.invoice_snapshot("SINV-0001")
            live_total = sum((e.amount for e in entries), Money(0))
            checked.append(invoice.outstanding_amount + live_total == INVOICE_TOTAL)

    reader = threading.Thread(target=check_until_stopped)
    reader.start()
    try:
        for _ in range(100):
            entry = pay(erp)
            erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)
    finally:
        stop.set()
        reader.join(timeout=10)

    assert checked
    assert all(checked)


def test_snapshot_lists_only_live_entries_of_that_invoice(erp):
    entry = pay(erp)
    pay_second_invoice(erp)
    cancelled = pay(erp, reference_no="pay_C", amount=Money.from_rupees_str("1000"))
    erp.cancel_payment_entry(Principal.AGENT_POSTER, cancelled.name)

    invoice, entries = erp.invoice_snapshot("SINV-0001")

    assert entries == (entry,)
    assert invoice.outstanding_amount == REMAINDER


@pytest.mark.parametrize(
    ("bad", "match"),
    [
        ("SINV-9999", "unknown invoice"),
        ("", "invoice_id must be a non-blank string"),
        (None, "invoice_id must be a non-blank string"),
    ],
)
def test_snapshot_rejects_unknown_or_blank_invoice(erp, bad, match):
    with pytest.raises(InvalidRequestError, match=match):
        erp.invoice_snapshot(bad)


def credit(
    erp,
    *,
    principal=Principal.AGENT_POSTER,
    invoice_id="SINV-0001",
    amount=PRIOR_PAYMENT,
    reference_no="CREDIT-A",
):
    return erp.record_credit(
        principal, invoice_id=invoice_id, amount=amount, reference_no=reference_no
    )


def test_credit_reduces_outstanding_and_is_kept_as_a_credit(clock, erp):
    clock.now = NOW + timedelta(minutes=5)

    entry = credit(erp)

    assert (entry.kind, entry.amount, entry.docstatus) == (EntryKind.CREDIT, PRIOR_PAYMENT, 1)
    assert erp.list_payment_entries("CREDIT-A") == [entry]
    invoice = erp.get_invoice("SINV-0001")
    assert (invoice.outstanding_amount, invoice.modified) == (REMAINDER, clock.now)


def test_recorded_payment_is_kept_as_a_payment(erp):
    assert pay(erp).kind is EntryKind.PAYMENT


def test_timeout_after_credit_then_retry_posts_once(erp):
    erp.inject_fault("record_credit", Fault.TIMEOUT_AFTER_APPLY)

    with pytest.raises(UpstreamTimeoutError):
        credit(erp)

    assert credit(erp) == erp.list_payment_entries("CREDIT-A")[0]
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_failure_before_credit_posts_nothing_and_leaves_payments_unfaulted(erp):
    erp.inject_fault("record_credit", Fault.FAIL_BEFORE_APPLY)
    pay_second_invoice(erp)

    with pytest.raises(UpstreamError) as failed:
        credit(erp)

    assert failed.value.retryable is True
    assert erp.list_payment_entries("CREDIT-A") == []
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        ({"principal": Principal.AGENT_READER}, PermissionDeniedError),
        ({"principal": "agent_poster"}, PermissionDeniedError),
        ({"amount": Money(0)}, InvalidRequestError),
        ({"amount": Money(4_800_001)}, InvalidRequestError),
        ({"amount": 100}, InvalidRequestError),
        ({"invoice_id": "SINV-9999"}, InvalidRequestError),
        ({"invoice_id": " "}, InvalidRequestError),
        ({"reference_no": ""}, InvalidRequestError),
    ],
)
def test_bad_credit_is_refused_and_writes_nothing(erp, bad, error):
    with pytest.raises(error):
        credit(erp, **bad)

    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL
    assert credit(erp).name == "PE-0001"


@pytest.mark.parametrize("docstatus", [0, 2])
def test_credit_on_an_invoice_that_is_not_submitted_is_rejected(docstatus):
    erp = StandInErp(
        clock=Clock(NOW), invoices=[make_invoice("SINV-0001", INVOICE_TOTAL, docstatus)]
    )

    with pytest.raises(InvalidRequestError, match="not submitted"):
        credit(erp)

    assert erp.list_payment_entries("CREDIT-A") == []


@pytest.mark.parametrize(("first", "second"), [(pay, credit), (credit, pay)])
def test_reference_no_cannot_be_shared_by_a_payment_and_a_credit(erp, first, second):
    first(erp, reference_no="ref-1")

    with pytest.raises(InvalidRequestError):
        second(erp, reference_no="ref-1")

    assert len(erp.list_payment_entries("ref-1")) == 1
    assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER


def test_cancelling_a_credit_restores_outstanding(erp):
    entry = credit(erp)

    cancelled = erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)

    assert (cancelled.kind, cancelled.docstatus) == (EntryKind.CREDIT, 2)
    assert erp.get_invoice("SINV-0001").outstanding_amount == INVOICE_TOTAL


def test_racing_record_credit_with_one_reference_posts_one_entry(clock, fast_thread_switching):
    for _ in range(50):
        erp = make_erp(clock)

        results = race(8, lambda _, erp=erp: credit(erp))

        assert len({r.name for r in results}) == 1
        assert erp.get_invoice("SINV-0001").outstanding_amount == REMAINDER
