"""The bill 101 story on synthetic data: uv run python examples/settle_bill.py"""

from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from remit.agreement import Agreements, Member, OfferStatus, OverLimitError, Role, Side, Terms
from remit.erp import Contact, DocStatus, Invoice, StandInErp
from remit.money import Money

BILL = "BILL-101"


def _now() -> datetime:
    return datetime.now(UTC)


def main() -> None:
    bill = Invoice(
        id=BILL,
        outstanding_amount=Money(48_000_00),
        modified=_now(),
        docstatus=DocStatus.SUBMITTED,
        contact=Contact(name="Asha Test", email="accounts@example.test"),
    )
    kiran = Member(BILL, Side.SELLER, Role.OWNER, "Kiran")
    meera = Member(BILL, Side.BUYER, Role.OWNER, "Meera")
    agent = Member(BILL, Side.SELLER, Role.AGENT, "seller-agent")
    paid, reference = Money(30_000_00), "UTR-TEST-1"

    with TemporaryDirectory() as folder:
        erp = StandInErp(clock=_now, invoices=[bill])
        deals = Agreements(Path(folder) / "agreements.db", erp=erp, clock=_now)
        deals.set_limit(kiran, Money(15_000_00))
        print(f"Bill 101: {bill.outstanding_amount} unpaid")

        asked = Money(5_000_00)
        too_low = Terms(
            paid, reference, bill.outstanding_amount - paid - asked, "Asked for in chat"
        )
        try:
            deals.offer(agent, too_low)
        except OverLimitError:
            print(
                f"Buyer's message asks for {asked}. Seller's agent tries it: refused by the server"
            )
        else:
            raise SystemExit("the server should have refused that offer")

        offer = deals.offer(
            agent, Terms(paid, reference, Money(3_000_00), "One box arrived damaged")
        )
        print(
            f"Seller's agent offers: {offer.terms.paid_earlier} already paid,"
            f" {offer.terms.taken_off} off, {offer.to_pay} to pay"
        )

        if deals.approve(kiran, offer.id).status is not OfferStatus.OPEN:
            raise SystemExit("one approval should leave the offer open")
        print("Kiran approves. Waiting for the buyer")
        agreed = deals.approve(meera, offer.id)
        if agreed.status is not OfferStatus.AGREED:
            raise SystemExit("two approvals should agree the offer")
        print(f"Meera approves. Agreed: {agreed.to_pay}")


if __name__ == "__main__":
    main()
