from enum import StrEnum
from typing import NamedTuple


class CaseState(StrEnum):
    OPEN = "OPEN"
    AWAITING_PROOF = "AWAITING_PROOF"
    LINK_ISSUED = "LINK_ISSUED"
    PAID_PENDING_POSTING = "PAID_PENDING_POSTING"
    PARTIALLY_PAID = "PARTIALLY_PAID"
    DISPUTED = "DISPUTED"
    ESCALATED = "ESCALATED"
    CLOSED = "CLOSED"


class Postcondition(StrEnum):
    VERIFIED = "VERIFIED"
    NOT_VERIFIED = "NOT_VERIFIED"


class IllegalTransitionError(Exception):
    pass


class LinkNotAllowedError(Exception):
    pass


_S = CaseState


class _Evidence(NamedTuple):
    postcondition: Postcondition | None = None
    human_action: bool = False


_PLAIN = _Evidence()
_VERIFIED_CLOSE = _Evidence(postcondition=Postcondition.VERIFIED)
_HUMAN_CLOSE = _Evidence(human_action=True)

# Each edge carries the evidence it needs; only the CLOSED edges need any.
_TRANSITIONS: dict[CaseState, dict[CaseState, _Evidence]] = {
    _S.OPEN: {
        _S.AWAITING_PROOF: _PLAIN,
        _S.LINK_ISSUED: _PLAIN,
        _S.DISPUTED: _PLAIN,
        _S.ESCALATED: _PLAIN,
        _S.PAID_PENDING_POSTING: _PLAIN,  # nothing left to pay
    },
    _S.AWAITING_PROOF: {_S.OPEN: _PLAIN, _S.DISPUTED: _PLAIN, _S.ESCALATED: _PLAIN},
    _S.LINK_ISSUED: {
        _S.AWAITING_PROOF: _PLAIN,
        _S.PAID_PENDING_POSTING: _PLAIN,
        _S.PARTIALLY_PAID: _PLAIN,
        _S.DISPUTED: _PLAIN,
        _S.ESCALATED: _PLAIN,
    },
    _S.PAID_PENDING_POSTING: {
        _S.CLOSED: _VERIFIED_CLOSE,
        _S.DISPUTED: _PLAIN,
        _S.ESCALATED: _PLAIN,
    },
    _S.PARTIALLY_PAID: {
        _S.OPEN: _PLAIN,
        _S.PAID_PENDING_POSTING: _PLAIN,
        _S.DISPUTED: _PLAIN,
        _S.ESCALATED: _PLAIN,
    },
    _S.DISPUTED: {_S.ESCALATED: _PLAIN},
    _S.ESCALATED: {_S.CLOSED: _HUMAN_CLOSE, _S.DISPUTED: _PLAIN},
    _S.CLOSED: {},
}
_OUTBOUND_STATES = frozenset({_S.OPEN, _S.AWAITING_PROOF, _S.LINK_ISSUED})
_LINK_CREATION_STATES = frozenset({_S.OPEN, _S.LINK_ISSUED})


def _as_state(value: object) -> CaseState:
    if not isinstance(value, str):
        raise TypeError("state must be a CaseState or str")
    try:
        return CaseState(value)
    except ValueError as exc:
        raise IllegalTransitionError(f"not a case state: {value!r}") from exc


class Case:
    def __init__(self, state: CaseState | str = CaseState.OPEN) -> None:
        self._state = _as_state(state)

    @property
    def state(self) -> CaseState:
        return self._state

    def transition(
        self,
        to: CaseState | str,
        *,
        postcondition: Postcondition | None = None,
        human_action: bool = False,
    ) -> None:
        target = _as_state(to)
        if postcondition is not None and not isinstance(postcondition, Postcondition):
            raise TypeError("postcondition must be a Postcondition or None")
        required = _TRANSITIONS[self.state].get(target)
        if required is None:
            raise IllegalTransitionError(f"{self.state} -> {target} is not allowed")
        if postcondition is not required.postcondition or human_action is not required.human_action:
            raise IllegalTransitionError(
                f"{self.state} -> {target} needs postcondition={required.postcondition} "
                f"and human_action={required.human_action}"
            )
        self._state = target

    def can_send_outbound(self) -> bool:
        return self.state in _OUTBOUND_STATES

    def require_link_creation(self, *, active_link_exists: bool) -> None:
        if active_link_exists:
            raise LinkNotAllowedError("an active link already exists for this invoice")
        if self.state not in _LINK_CREATION_STATES:
            raise LinkNotAllowedError(f"no link may be created in {self.state}")
