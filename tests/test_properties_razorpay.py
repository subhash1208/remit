import string
from datetime import timedelta

import pytest
from conftest import NOW, REMAINDER, Clock, request_link
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from remit.errors import Fault, InvalidRequestError, UpstreamError, UpstreamTimeoutError
from remit.money import Money
from remit.razorpay import LinkStatus, SimulatedRazorpay

SHORT = Money.from_rupees_str("17999.99")
IDENT = string.ascii_letters + string.digits
INVOICE_IDS = st.text(alphabet=IDENT, min_size=1, max_size=30)
SEQS = st.integers(min_value=1, max_value=999)
PAISE_AMOUNTS = st.integers(min_value=1, max_value=10**9)


class LinkReferenceMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.razorpay = SimulatedRazorpay(clock=Clock(NOW))
        self.links: dict[str, str] = {}

    @rule(seq=st.integers(min_value=1, max_value=4), paise=st.integers(min_value=1, max_value=3))
    def create(self, seq, paise):
        reference = f"SINV-0001-{seq}"
        if reference in self.links:
            with pytest.raises(InvalidRequestError, match="already exists"):
                request_link(self.razorpay, seq=seq, amount=Money(paise * 100))
        else:
            link = request_link(self.razorpay, seq=seq, amount=Money(paise * 100))
            assert link.reference_id == reference
            self.links[reference] = link.id

    @rule(seq=st.integers(min_value=1, max_value=4))
    def cancel(self, seq):
        reference = f"SINV-0001-{seq}"
        if reference in self.links:
            assert self.razorpay.cancel(self.links[reference]).status is LinkStatus.CANCELLED

    @invariant()
    def one_link_per_reference_id(self):
        assert self.razorpay.link_count == len(self.links)
        for reference, link_id in self.links.items():
            found = self.razorpay.fetch_by_reference_id(reference)
            assert found is not None
            assert found.id == link_id


TestLinkReferenceUniqueness = LinkReferenceMachine.TestCase
TestLinkReferenceUniqueness.settings = settings(
    max_examples=100, stateful_step_count=30, deadline=None
)


@settings(max_examples=150, deadline=None)
@given(invoice=INVOICE_IDS, seq=SEQS, paise=PAISE_AMOUNTS)
def test_timeout_after_create_leaves_the_link_findable_by_reference(invoice, seq, paise):
    razorpay = SimulatedRazorpay(clock=Clock(NOW))
    razorpay.inject_fault("create_link", Fault.TIMEOUT_AFTER_APPLY)
    amount = Money(paise)

    with pytest.raises(UpstreamTimeoutError):
        request_link(razorpay, invoice=invoice, seq=seq, amount=amount)

    found = razorpay.fetch_by_reference_id(f"{invoice}-{seq}")
    assert found is not None
    assert found.amount == amount
    assert found.status is LinkStatus.CREATED
    assert razorpay.link_count == 1


@settings(max_examples=150, deadline=None)
@given(invoice=INVOICE_IDS, seq=SEQS, paise=PAISE_AMOUNTS)
def test_failure_before_create_leaves_no_link_and_a_retry_creates_it(invoice, seq, paise):
    razorpay = SimulatedRazorpay(clock=Clock(NOW))
    razorpay.inject_fault("create_link", Fault.FAIL_BEFORE_APPLY)

    with pytest.raises(UpstreamError) as failed:
        request_link(razorpay, invoice=invoice, seq=seq, amount=Money(paise))

    assert failed.value.retryable is True
    assert not isinstance(failed.value, UpstreamTimeoutError)
    assert razorpay.fetch_by_reference_id(f"{invoice}-{seq}") is None
    assert razorpay.link_count == 0
    retried = request_link(razorpay, invoice=invoice, seq=seq, amount=Money(paise))
    assert retried.reference_id == f"{invoice}-{seq}"


@settings(max_examples=150, deadline=None)
@given(ops=st.lists(st.sampled_from(["cancel", "pay", "pay_short"]), max_size=8))
def test_paid_and_cancelled_links_never_transition(ops):
    razorpay = SimulatedRazorpay(clock=Clock(NOW))
    link = request_link(razorpay)
    expected = LinkStatus.CREATED

    for op in ops:
        if op == "cancel":
            if expected is LinkStatus.PAID:
                with pytest.raises(InvalidRequestError):
                    razorpay.cancel(link.id)
            else:
                assert razorpay.cancel(link.id).status is LinkStatus.CANCELLED
                expected = LinkStatus.CANCELLED
        elif op == "pay" and expected is LinkStatus.CREATED:
            razorpay.simulate_customer_payment(link.id, REMAINDER)
            expected = LinkStatus.PAID
        else:
            amount = SHORT if op == "pay_short" else REMAINDER
            with pytest.raises(InvalidRequestError):
                razorpay.simulate_customer_payment(link.id, amount)
        assert razorpay.fetch(link.id).status is expected


@settings(max_examples=150, deadline=None)
@given(seq=st.integers(min_value=1, max_value=10**6), over=st.booleans())
def test_reference_id_of_forty_characters_is_accepted_and_forty_one_is_rejected(seq, over):
    razorpay = SimulatedRazorpay(clock=Clock(NOW))
    invoice = "X" * (40 - len(f"-{seq}") + int(over))

    if over:
        with pytest.raises(InvalidRequestError, match="longer than 40"):
            request_link(razorpay, invoice=invoice, seq=seq)
        assert razorpay.link_count == 0
    else:
        assert len(request_link(razorpay, invoice=invoice, seq=seq).reference_id) == 40


@settings(max_examples=150, deadline=None)
@given(offset=st.integers(min_value=-3600, max_value=7200))
def test_expiry_is_accepted_exactly_when_at_least_twenty_minutes_ahead(offset):
    razorpay = SimulatedRazorpay(clock=Clock(NOW))
    expire_by = NOW + timedelta(seconds=offset)

    if offset >= 20 * 60:
        assert request_link(razorpay, expire_by=expire_by).status is LinkStatus.CREATED
    else:
        with pytest.raises(InvalidRequestError):
            request_link(razorpay, expire_by=expire_by)
        assert razorpay.link_count == 0


@settings(max_examples=150, deadline=None)
@given(paise=st.integers(min_value=0, max_value=10**12))
def test_link_amount_is_accepted_exactly_when_positive(paise):
    razorpay = SimulatedRazorpay(clock=Clock(NOW))

    if paise == 0:
        with pytest.raises(InvalidRequestError):
            request_link(razorpay, amount=Money(paise))
        assert razorpay.link_count == 0
    else:
        assert request_link(razorpay, amount=Money(paise)).amount == Money(paise)


@settings(max_examples=150, deadline=None)
@given(seconds_early=st.integers(min_value=1, max_value=3600))
def test_payment_strictly_before_expire_by_is_accepted(seconds_early):
    clock = Clock(NOW)
    razorpay = SimulatedRazorpay(clock=clock)
    link = request_link(razorpay)
    clock.now = NOW + timedelta(hours=1) - timedelta(seconds=seconds_early)

    assert razorpay.simulate_customer_payment(link.id, REMAINDER).captured is True


@settings(max_examples=100, deadline=None)
@given(count=st.integers(min_value=3, max_value=8))
def test_payment_ids_are_distinct_across_links(count):
    razorpay = SimulatedRazorpay(clock=Clock(NOW))
    payments = [
        razorpay.simulate_customer_payment(request_link(razorpay, seq=seq).id, REMAINDER)
        for seq in range(1, count + 1)
    ]

    assert len({payment.payment_id for payment in payments}) == count


@settings(max_examples=150, deadline=None)
@given(paise=PAISE_AMOUNTS)
def test_equal_but_distinct_money_pays_a_link_of_that_amount(paise):
    razorpay = SimulatedRazorpay(clock=Clock(NOW))
    link = request_link(razorpay, amount=Money(paise))
    paid = Money(paise)
    assert paid is not link.amount

    payment = razorpay.simulate_customer_payment(link.id, paid)

    assert payment.captured is True
    assert razorpay.fetch(link.id).status is LinkStatus.PAID


@settings(max_examples=100, deadline=None)
@given(seconds_late=st.integers(min_value=0, max_value=10**6))
def test_payment_at_or_after_expire_by_is_rejected_and_link_is_expired(seconds_late):
    clock = Clock(NOW)
    razorpay = SimulatedRazorpay(clock=clock)
    link = request_link(razorpay)
    clock.now = NOW + timedelta(hours=1, seconds=seconds_late)

    with pytest.raises(InvalidRequestError):
        razorpay.simulate_customer_payment(link.id, REMAINDER)
    assert razorpay.fetch(link.id).status is LinkStatus.EXPIRED


@settings(max_examples=150, deadline=None)
@given(
    ops=st.lists(st.sampled_from(["cancel", "pay", "pay_short"]), min_size=1, max_size=8),
    seconds_late=st.integers(min_value=0, max_value=10**6),
)
def test_expired_links_never_transition(ops, seconds_late):
    clock = Clock(NOW)
    razorpay = SimulatedRazorpay(clock=clock)
    link = request_link(razorpay)
    clock.now = NOW + timedelta(hours=1, seconds=seconds_late)
    with pytest.raises(InvalidRequestError):
        razorpay.simulate_customer_payment(link.id, REMAINDER)

    attempts = {
        "cancel": lambda: razorpay.cancel(link.id),
        "pay": lambda: razorpay.simulate_customer_payment(link.id, REMAINDER),
        "pay_short": lambda: razorpay.simulate_customer_payment(link.id, SHORT),
    }
    for op in ops:
        with pytest.raises(InvalidRequestError):
            attempts[op]()
        assert razorpay.fetch(link.id).status is LinkStatus.EXPIRED
