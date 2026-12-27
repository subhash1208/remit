from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from enum import StrEnum

from remit.money import Money


class UpstreamError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


# Outcome unknown: the write may have happened. Reconcile; never blind-retry.
class UpstreamTimeoutError(UpstreamError):
    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)


class PermissionDeniedError(Exception):
    pass


class InvalidRequestError(Exception):
    pass


class Fault(StrEnum):
    TIMEOUT_AFTER_APPLY = "timeout_after_apply"
    FAIL_BEFORE_APPLY = "fail_before_apply"


class FaultInjector:
    """Applies at most one armed fault per operation to that operation's next call."""

    def __init__(self, system: str, operations: frozenset[str]) -> None:
        self._system = system
        self._operations = operations
        self._armed: dict[str, Fault] = {}

    def arm(self, operation: str, fault: Fault) -> None:
        if not isinstance(operation, str) or operation not in self._operations:
            raise InvalidRequestError(f"unknown {self._system} operation {operation}")
        if not isinstance(fault, Fault):
            raise InvalidRequestError("fault must be a Fault member")
        self._armed[operation] = fault

    def run[T](self, operation: str, write: Callable[[], T]) -> T:
        fault = self._armed.pop(operation, None)
        if fault is Fault.FAIL_BEFORE_APPLY:
            raise UpstreamError(f"{operation} failed before applying", retryable=True)
        # A rejected write drops an armed timeout: nothing was applied, so nothing is unknown.
        result = write()
        if fault is Fault.TIMEOUT_AFTER_APPLY:
            raise UpstreamTimeoutError(f"{operation} applied but timed out; outcome unknown")
        return result


class KeyedLock:
    """A reentrant lock per key: writes to one key serialise, other keys do not wait.

    Keys are never evicted; that is accepted for a simulator with a bounded key set.
    """

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.RLock] = {}

    @contextmanager
    def hold(self, key: str) -> Iterator[None]:
        with self._guard:
            if key not in self._locks:
                self._locks[key] = threading.RLock()
            lock = self._locks[key]
        with lock:
            yield


def require_text(value: object, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise InvalidRequestError(f"{name} must be a non-blank string")


def require_money(value: object, name: str) -> None:
    if not isinstance(value, Money):
        raise InvalidRequestError(f"{name} must be Money")


def require_aware(value: object, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def read_clock(clock: Callable[[], datetime]) -> datetime:
    now = clock()
    if not isinstance(now, datetime):
        raise TypeError("clock must return a datetime")
    require_aware(now, "clock's datetime")
    return now
