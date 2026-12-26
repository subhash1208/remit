import pytest

from remit.case import (
    Case,
    CaseState,
    IllegalTransitionError,
    LinkNotAllowedError,
    Postcondition,
)

S = CaseState

LEGAL_PAIRS = [
    (S.OPEN, S.AWAITING_PROOF),
    (S.OPEN, S.LINK_ISSUED),
    (S.OPEN, S.DISPUTED),
    (S.OPEN, S.ESCALATED),
    (S.OPEN, S.PAID_PENDING_POSTING),  # nothing left to pay
    (S.AWAITING_PROOF, S.OPEN),
    (S.AWAITING_PROOF, S.DISPUTED),
    (S.AWAITING_PROOF, S.ESCALATED),
    (S.LINK_ISSUED, S.AWAITING_PROOF),
    (S.LINK_ISSUED, S.PAID_PENDING_POSTING),
    (S.LINK_ISSUED, S.PARTIALLY_PAID),
    (S.LINK_ISSUED, S.DISPUTED),
    (S.LINK_ISSUED, S.ESCALATED),
    (S.PAID_PENDING_POSTING, S.DISPUTED),
    (S.PAID_PENDING_POSTING, S.ESCALATED),
    (S.PARTIALLY_PAID, S.OPEN),
    (S.PARTIALLY_PAID, S.PAID_PENDING_POSTING),
    (S.PARTIALLY_PAID, S.DISPUTED),
    (S.PARTIALLY_PAID, S.ESCALATED),
    (S.DISPUTED, S.ESCALATED),
    (S.ESCALATED, S.DISPUTED),
]
CLOSING_PAIRS = [(S.PAID_PENDING_POSTING, S.CLOSED), (S.ESCALATED, S.CLOSED)]
ILLEGAL_PAIRS = [
    (src, dst)
    for src in S
    for dst in S
    if (src, dst) not in LEGAL_PAIRS and (src, dst) not in CLOSING_PAIRS
]


def test_new_case_starts_open():
    assert Case().state is S.OPEN


@pytest.mark.parametrize(("src", "dst"), LEGAL_PAIRS)
def test_legal_transition_moves_to_target(src, dst):
    case = Case(src)
    case.transition(dst)
    assert case.state is dst


def test_s1_closes_only_after_verified_postcondition():
    case = Case()
    case.transition(S.LINK_ISSUED)
    case.transition(S.PAID_PENDING_POSTING)
    case.transition(S.CLOSED, postcondition=Postcondition.VERIFIED)
    assert case.state is S.CLOSED


@pytest.mark.parametrize("postcondition", [None, Postcondition.NOT_VERIFIED])
def test_paid_pending_posting_cannot_close_without_verified_postcondition(postcondition):
    case = Case(S.PAID_PENDING_POSTING)
    with pytest.raises(IllegalTransitionError):
        case.transition(S.CLOSED, postcondition=postcondition)
    assert case.state is S.PAID_PENDING_POSTING


def test_escalated_case_closes_on_explicit_human_action():
    case = Case(S.ESCALATED)
    case.transition(S.CLOSED, human_action=True)
    assert case.state is S.CLOSED


@pytest.mark.parametrize("evidence", [{}, {"postcondition": Postcondition.VERIFIED}])
def test_escalated_case_cannot_close_without_human_action(evidence):
    case = Case(S.ESCALATED)
    with pytest.raises(IllegalTransitionError):
        case.transition(S.CLOSED, **evidence)
    assert case.state is S.ESCALATED


@pytest.mark.parametrize(
    "state", [S.OPEN, S.AWAITING_PROOF, S.LINK_ISSUED, S.PARTIALLY_PAID, S.DISPUTED]
)
def test_closing_with_verified_and_human_action_from_non_closing_state_raises(state):
    case = Case(state)
    with pytest.raises(IllegalTransitionError):
        case.transition(S.CLOSED, postcondition=Postcondition.VERIFIED, human_action=True)
    assert case.state is state


def test_paid_pending_posting_cannot_close_on_human_action_alone():
    case = Case(S.PAID_PENDING_POSTING)
    with pytest.raises(IllegalTransitionError):
        case.transition(S.CLOSED, human_action=True)
    assert case.state is S.PAID_PENDING_POSTING


@pytest.mark.parametrize(
    ("state", "target"),
    [
        (S.OPEN, S.AWAITING_PROOF),
        (S.LINK_ISSUED, S.PAID_PENDING_POSTING),
        (S.ESCALATED, S.DISPUTED),
    ],
)
def test_human_action_on_a_non_closing_transition_is_rejected(state, target):
    case = Case(state)
    with pytest.raises(IllegalTransitionError):
        case.transition(target, human_action=True)
    assert case.state is state


@pytest.mark.parametrize("postcondition", ["VERIFIED", True, 1])
def test_postcondition_that_is_not_a_postcondition_member_raises_type_error(postcondition):
    case = Case(S.PAID_PENDING_POSTING)
    with pytest.raises(TypeError):
        case.transition(S.CLOSED, postcondition=postcondition)
    assert case.state is S.PAID_PENDING_POSTING


@pytest.mark.parametrize(
    ("state", "target"),
    [
        (S.OPEN, S.AWAITING_PROOF),
        (S.LINK_ISSUED, S.PAID_PENDING_POSTING),
        (S.ESCALATED, S.DISPUTED),
    ],
)
def test_postcondition_on_a_non_closing_transition_is_rejected(state, target):
    case = Case(state)
    with pytest.raises(IllegalTransitionError):
        case.transition(target, postcondition=Postcondition.NOT_VERIFIED)
    assert case.state is state


@pytest.mark.parametrize("human_action", [1, "yes"])
def test_escalated_close_requires_literal_true_human_action(human_action):
    case = Case(S.ESCALATED)
    with pytest.raises(IllegalTransitionError):
        case.transition(S.CLOSED, human_action=human_action)
    assert case.state is S.ESCALATED


@pytest.mark.parametrize("state", [S.PAID_PENDING_POSTING, S.ESCALATED])
def test_closing_by_plain_string_without_evidence_is_refused(state):
    case = Case(state)
    with pytest.raises(IllegalTransitionError):
        case.transition("CLOSED")
    assert case.state is state


def test_closing_by_plain_string_with_human_action_closes_as_real_state():
    case = Case(S.ESCALATED)
    case.transition("CLOSED", human_action=True)
    assert case.state is S.CLOSED


@pytest.mark.parametrize("value", ["BOGUS", "closed", ""])
def test_unknown_target_string_raises_illegal_transition(value):
    case = Case(S.OPEN)
    with pytest.raises(IllegalTransitionError):
        case.transition(value)
    assert case.state is S.OPEN


def test_unknown_state_string_at_construction_raises():
    with pytest.raises(IllegalTransitionError, match="not a case state"):
        Case("BOGUS")


@pytest.mark.parametrize("value", [None, 1, ["OPEN"]])
def test_non_string_state_at_construction_raises_type_error(value):
    with pytest.raises(TypeError):
        Case(value)


@pytest.mark.parametrize("value", [None, 1, ["CLOSED"]])
def test_non_string_transition_target_raises_type_error(value):
    case = Case(S.ESCALATED)
    with pytest.raises(TypeError):
        case.transition(value, human_action=True)
    assert case.state is S.ESCALATED


@pytest.mark.parametrize("postcondition", [Postcondition.VERIFIED, Postcondition.NOT_VERIFIED])
def test_escalated_human_close_rejects_an_unused_postcondition(postcondition):
    case = Case(S.ESCALATED)
    with pytest.raises(IllegalTransitionError):
        case.transition(S.CLOSED, postcondition=postcondition, human_action=True)
    assert case.state is S.ESCALATED


def test_verified_close_rejects_an_unused_human_action():
    case = Case(S.PAID_PENDING_POSTING)
    with pytest.raises(IllegalTransitionError):
        case.transition(S.CLOSED, postcondition=Postcondition.VERIFIED, human_action=True)
    assert case.state is S.PAID_PENDING_POSTING


def test_state_string_at_construction_is_normalised():
    assert Case("OPEN").state is S.OPEN


@pytest.mark.parametrize(("src", "dst"), ILLEGAL_PAIRS)
def test_illegal_transition_raises_and_keeps_state(src, dst):
    case = Case(src)
    with pytest.raises(IllegalTransitionError):
        case.transition(dst)
    assert case.state is src


@pytest.mark.parametrize(
    ("state", "allowed"),
    [
        (S.OPEN, True),
        (S.AWAITING_PROOF, True),
        (S.LINK_ISSUED, True),
        (S.PAID_PENDING_POSTING, False),
        (S.PARTIALLY_PAID, False),
        (S.DISPUTED, False),
        (S.ESCALATED, False),
        (S.CLOSED, False),
    ],
)
def test_outbound_messages_allowed_only_in_open_awaiting_proof_link_issued(state, allowed):
    assert Case(state).can_send_outbound() is allowed


@pytest.mark.parametrize("state", [S.OPEN, S.LINK_ISSUED])
def test_link_creation_allowed_in_open_or_link_issued_without_active_link(state):
    Case(state).require_link_creation(active_link_exists=False)


def test_no_link_while_payment_claim_is_unverified():
    with pytest.raises(LinkNotAllowedError):
        Case(S.AWAITING_PROOF).require_link_creation(active_link_exists=False)


@pytest.mark.parametrize("state", [S.OPEN, S.LINK_ISSUED])
def test_no_second_link_while_one_is_active(state):
    with pytest.raises(LinkNotAllowedError):
        Case(state).require_link_creation(active_link_exists=True)


@pytest.mark.parametrize(
    "state", [S.PAID_PENDING_POSTING, S.PARTIALLY_PAID, S.DISPUTED, S.ESCALATED, S.CLOSED]
)
def test_no_link_creation_in_other_states(state):
    with pytest.raises(LinkNotAllowedError):
        Case(state).require_link_creation(active_link_exists=False)


def test_state_cannot_be_assigned_from_outside():
    case = Case(S.ESCALATED)

    with pytest.raises(AttributeError):
        case.state = S.CLOSED

    assert case.state is S.ESCALATED


def test_claim_during_link_issued_moves_to_awaiting_proof_and_blocks_new_links():
    case = Case(S.LINK_ISSUED)

    case.transition(S.AWAITING_PROOF)

    assert case.state is S.AWAITING_PROOF
    with pytest.raises(LinkNotAllowedError):
        case.require_link_creation(active_link_exists=False)
