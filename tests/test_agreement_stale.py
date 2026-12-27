"""`Agreements.offer` with a bill read older than the newest offer's, when no deal stands."""

from dataclasses import replace
from datetime import timedelta

import pytest
from conftest import BUYER, NOW, SELLER, TERMS

from remit.agreement import OfferStatus, StaleOfferError, Terms
from remit.money import Money


@pytest.mark.parametrize("state", [OfferStatus.OPEN, OfferStatus.REJECTED, OfferStatus.EXPIRED])
@pytest.mark.parametrize(
    "changes", [{}, {"outstanding_amount": Money(47_000_00)}], ids=["same amount", "other amount"]
)
def test_offer_on_an_older_bill_read_is_stale_and_saves_nothing(
    world, clock, monkeypatch, state, changes
):
    deals = world.services.agreements
    offer = world.offer()
    if state is OfferStatus.OPEN:
        deals.approve(SELLER, offer.id)
    elif state is OfferStatus.REJECTED:
        deals.reject(BUYER, offer.id)
    else:
        clock.now = offer.expires_at
    standing, history = deals.current(SELLER), deals.history(SELLER)
    assert standing.status is state
    real = world.erp.get_invoice
    older = {"modified": NOW - timedelta(microseconds=1), **changes}
    monkeypatch.setattr(world.erp, "get_invoice", lambda bill_id: replace(real(bill_id), **older))

    with pytest.raises(StaleOfferError):
        deals.offer(SELLER, Terms())

    assert deals.history(SELLER) == history
    assert deals.current(SELLER) == standing
    if state is OfferStatus.OPEN:
        # The approval given before the refused offer still counts towards the deal.
        monkeypatch.setattr(world.erp, "get_invoice", real)
        assert deals.approve(BUYER, offer.id).status is OfferStatus.AGREED
        assert deals.current(SELLER).terms == TERMS
