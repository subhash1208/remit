import threading

import pytest
from conftest import NOW, NoUtcOffset

from remit.errors import (
    Fault,
    FaultInjector,
    InvalidRequestError,
    KeyedLock,
    UpstreamError,
    UpstreamTimeoutError,
    read_clock,
    require_money,
)
from remit.money import Money


def make_injector() -> FaultInjector:
    return FaultInjector("TEST", frozenset({"write", "other"}))


def test_read_clock_rejects_a_clock_that_returns_no_datetime():
    with pytest.raises(TypeError, match="clock must return a datetime"):
        read_clock(lambda: "2026-11-13T13:48:00+05:30")


def test_read_clock_rejects_a_tzinfo_that_gives_no_offset():
    with pytest.raises(ValueError, match="timezone-aware"):
        read_clock(lambda: NOW.replace(tzinfo=NoUtcOffset()))


def test_holders_of_the_same_key_are_serialised():
    lock = KeyedLock()
    inside = threading.Event()
    release = threading.Event()
    second_entered = threading.Event()

    def first() -> None:
        with lock.hold("SINV-0001"):
            inside.set()
            release.wait(timeout=5)

    def second() -> None:
        with lock.hold("SINV-0001"):
            second_entered.set()

    holder = threading.Thread(target=first, daemon=True)
    waiter = threading.Thread(target=second, daemon=True)
    holder.start()
    assert inside.wait(timeout=5)
    waiter.start()

    assert not second_entered.wait(timeout=0.2)
    release.set()
    holder.join(timeout=5)
    waiter.join(timeout=5)
    assert second_entered.is_set()


def test_different_keys_do_not_wait_for_each_other():
    lock = KeyedLock()
    other_entered = threading.Event()

    def other() -> None:
        with lock.hold("SINV-0002"):
            other_entered.set()

    with lock.hold("SINV-0001"):
        thread = threading.Thread(target=other, daemon=True)
        thread.start()
        thread.join(timeout=5)

    assert other_entered.is_set()


def test_the_same_thread_can_reenter_a_key_it_holds():
    lock = KeyedLock()
    reentered = threading.Event()

    def nested() -> None:
        with lock.hold("SINV-0001"), lock.hold("SINV-0001"):
            reentered.set()

    thread = threading.Thread(target=nested, daemon=True)
    thread.start()
    thread.join(timeout=5)

    assert reentered.is_set()


@pytest.mark.parametrize("value", [18000.0, 18000, "18000", None])
def test_require_money_rejects_anything_that_is_not_money(value):
    with pytest.raises(InvalidRequestError, match="amount must be Money"):
        require_money(value, "amount")


def test_require_money_accepts_money():
    require_money(Money(1), "amount")


def test_unarmed_run_returns_the_write_result_and_writes_once():
    calls = []

    def write():
        calls.append("write")
        return "done"

    assert make_injector().run("write", write) == "done"
    assert calls == ["write"]


def test_fail_before_apply_skips_the_write_and_is_retryable():
    injector = make_injector()
    injector.arm("write", Fault.FAIL_BEFORE_APPLY)
    calls = []

    with pytest.raises(UpstreamError) as failed:
        injector.run("write", lambda: calls.append("write"))

    assert calls == []
    assert failed.value.retryable is True
    assert not isinstance(failed.value, UpstreamTimeoutError)


def test_timeout_after_apply_writes_then_raises_a_non_retryable_timeout():
    injector = make_injector()
    injector.arm("write", Fault.TIMEOUT_AFTER_APPLY)
    calls = []

    with pytest.raises(UpstreamTimeoutError) as timed_out:
        injector.run("write", lambda: calls.append("write"))

    assert calls == ["write"]
    assert timed_out.value.retryable is False


def test_fault_is_consumed_by_the_next_call():
    injector = make_injector()
    injector.arm("write", Fault.FAIL_BEFORE_APPLY)

    with pytest.raises(UpstreamError):
        injector.run("write", lambda: "never")

    assert injector.run("write", lambda: "done") == "done"


def test_rejection_from_the_write_propagates_and_still_consumes_the_fault():
    injector = make_injector()
    injector.arm("write", Fault.TIMEOUT_AFTER_APPLY)

    def reject():
        raise InvalidRequestError("rejected")

    with pytest.raises(InvalidRequestError):
        injector.run("write", reject)

    assert injector.run("write", lambda: "done") == "done"


def test_a_later_arm_replaces_an_earlier_fault_on_the_same_operation():
    injector = make_injector()
    injector.arm("write", Fault.FAIL_BEFORE_APPLY)
    injector.arm("write", Fault.TIMEOUT_AFTER_APPLY)
    calls = []

    with pytest.raises(UpstreamTimeoutError):
        injector.run("write", lambda: calls.append("write"))

    assert calls == ["write"]


def test_fault_on_one_operation_leaves_another_untouched():
    injector = make_injector()
    injector.arm("write", Fault.FAIL_BEFORE_APPLY)

    assert injector.run("other", lambda: "done") == "done"

    with pytest.raises(UpstreamError):
        injector.run("write", lambda: "never")


def test_arm_rejects_an_operation_the_system_does_not_have():
    with pytest.raises(InvalidRequestError, match="unknown TEST operation nope"):
        make_injector().arm("nope", Fault.FAIL_BEFORE_APPLY)


@pytest.mark.parametrize("operation", [["write"], {"write": 1}, None, 7])
def test_arm_rejects_an_operation_that_is_not_a_string(operation):
    with pytest.raises(InvalidRequestError, match="unknown TEST operation"):
        make_injector().arm(operation, Fault.FAIL_BEFORE_APPLY)


def test_arm_rejects_a_value_that_is_not_a_fault_member():
    with pytest.raises(InvalidRequestError, match="must be a Fault"):
        make_injector().arm("write", "fail_before_apply")
