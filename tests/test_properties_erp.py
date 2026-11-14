import pytest
from conftest import NOW, make_invoice
from hypothesis import example, given, settings
from hypothesis import strategies as st

from remit.erp import Principal, StandInErp
from remit.errors import InvalidRequestError, PermissionDeniedError
from remit.money import Money

INVOICE_ID = "SINV-0001"


def make_erp(total: int) -> StandInErp:
    return StandInErp(clock=lambda: NOW, invoices=[make_invoice(INVOICE_ID, Money(total))])


@settings(max_examples=150, deadline=None)
@given(principal=st.text())
@example(principal="agent_poster")
def test_any_string_in_place_of_a_principal_is_denied_every_write(principal):
    total = 4_800_000
    erp = make_erp(total)
    entry = erp.record_payment(
        Principal.AGENT_POSTER,
        invoice_id=INVOICE_ID,
        amount=Money(1_800_000),
        reference_no="pay_A",
    )

    with pytest.raises(PermissionDeniedError):
        erp.record_payment(
            principal,
            invoice_id=INVOICE_ID,
            amount=Money(100),
            reference_no="pay_B",
        )
    with pytest.raises(PermissionDeniedError):
        erp.cancel_payment_entry(principal, entry.name)

    assert erp.list_payment_entries("pay_B") == []
    assert erp.list_payment_entries("pay_A") == [entry]
    assert erp.get_invoice(INVOICE_ID).outstanding_amount == Money(3_000_000)


@settings(max_examples=200, deadline=None)
@given(
    total=st.integers(min_value=1, max_value=10**12),
    ops=st.lists(
        st.one_of(
            st.tuples(st.just("pay"), st.integers(min_value=0, max_value=2 * 10**12)),
            st.tuples(st.just("cancel"), st.integers(min_value=0, max_value=20)),
        ),
        max_size=12,
    ),
)
def test_outstanding_plus_live_allocations_always_equals_the_invoice_total(total, ops):
    erp = make_erp(total)
    live = []

    for step, (kind, value) in enumerate(ops):
        before = erp.get_invoice(INVOICE_ID).outstanding_amount.paise
        if kind == "pay":
            try:
                entry = erp.record_payment(
                    Principal.AGENT_POSTER,
                    invoice_id=INVOICE_ID,
                    amount=Money(value),
                    reference_no=f"pay_{step}",
                )
            except InvalidRequestError:
                assert value == 0 or value > before
                assert erp.get_invoice(INVOICE_ID).outstanding_amount.paise == before
            else:
                assert 0 < value <= before
                assert erp.get_invoice(INVOICE_ID).outstanding_amount.paise == before - value
                live.append(entry)
        elif live:
            entry = live.pop(value % len(live))
            erp.cancel_payment_entry(Principal.AGENT_POSTER, entry.name)
            assert (
                erp.get_invoice(INVOICE_ID).outstanding_amount.paise == before + entry.amount.paise
            )

        allocated = sum(item.amount.paise for item in live)
        assert erp.get_invoice(INVOICE_ID).outstanding_amount.paise + allocated == total


@settings(max_examples=150, deadline=None)
@given(
    terms=st.integers(min_value=2, max_value=10**12).flatmap(
        lambda total: st.tuples(st.just(total), st.integers(min_value=1, max_value=total))
    )
)
def test_reused_reference_no_replays_same_terms_and_conflicts_on_different_terms(terms):
    total, amount = terms
    other = amount % total + 1
    erp = make_erp(total)
    first = erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=INVOICE_ID, amount=Money(amount), reference_no="pay_A"
    )

    replay = erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=INVOICE_ID, amount=Money(amount), reference_no="pay_A"
    )
    assert replay == first
    assert erp.list_payment_entries("pay_A") == [first]
    assert erp.get_invoice(INVOICE_ID).outstanding_amount == Money(total - amount)

    with pytest.raises(InvalidRequestError, match="other terms"):
        erp.record_payment(
            Principal.AGENT_POSTER, invoice_id=INVOICE_ID, amount=Money(other), reference_no="pay_A"
        )
    assert erp.list_payment_entries("pay_A") == [first]
    assert erp.get_invoice(INVOICE_ID).outstanding_amount == Money(total - amount)
