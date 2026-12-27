from pathlib import Path
from tempfile import TemporaryDirectory

from conftest import NOW, make_invoice
from hypothesis import example, given, settings
from hypothesis import strategies as st

from remit.agreement import Agreements, Member, Role, Side, Terms
from remit.erp import StandInErp
from remit.money import Money

SELLER = Member("BILL-101", Side.SELLER, Role.OWNER, "kiran")


@st.composite
def splits(draw):
    outstanding = draw(st.integers(0, 10**15))
    paid = draw(st.integers(0, outstanding))
    return outstanding, paid, draw(st.integers(0, outstanding - paid))


@settings(max_examples=100, deadline=None)
@given(split=splits())
@example(split=(0, 0, 0))
@example(split=(4_800_000, 3_000_000, 1_800_000))
def test_to_pay_is_outstanding_less_both_deductions(split):
    outstanding, paid, off = split
    erp = StandInErp(clock=lambda: NOW, invoices=[make_invoice("BILL-101", Money(outstanding))])
    with TemporaryDirectory() as folder:
        deals = Agreements(Path(folder) / "a.db", erp=erp, clock=lambda: NOW)
        offer = deals.offer(SELLER, Terms(Money(paid), "UTR-TEST-1", Money(off), "Damaged"))

        assert offer.to_pay.paise == outstanding - paid - off
        assert deals.current(SELLER) == offer
