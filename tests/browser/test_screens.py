"""The screens off the straight path: rejected, escalated, nothing to pay, a close that failed."""

from demo_stage import BILL, SELLER_101
from playwright.sync_api import expect

from browser.stage import words
from remit.agreement import Member, Role, Side, Terms
from remit.case import CaseState
from remit.erp import Principal
from remit.errors import Fault
from remit.money import Money

BUYER_101 = Member(BILL, Side.BUYER, Role.OWNER, "meera")
NOTHING_LEFT = Terms(Money(45_000_00), "UTR-DEMO-0001", Money(3_000_00), "Damaged")
_BUTTONS = '[data-focus="approve"], [data-focus="reject"], [data-focus="pay"]'


def both_approve(stage):
    agreements = stage.demo.services.agreements
    for member in (SELLER_101, BUYER_101):
        agreements.approve(member, stage.offer().id)


def pair(stage):
    return stage.join("kiran"), stage.join("meera")


def test_saying_no_is_explained_to_both_sides_and_takes_the_buttons_away(stage):
    stage.step_until(lambda: stage.offer() is not None)
    kiran, meera = pair(stage)

    meera.locator('[data-focus="reject"]').click()

    for page in (kiran, meera):
        expect(page.locator(".next")).to_contain_text(words("en", "w_rejected"))
        expect(page.locator(_BUTTONS)).to_have_count(0)


def test_changed_bill_after_agreement_hands_both_sides_over_to_people(stage):
    stage.step_until(lambda: stage.offer() is not None)
    kiran, meera = pair(stage)
    listed = kiran.locator(f'.bills [data-focus="{BILL}"]')
    expect(listed).to_contain_text(words("en", "w_reason_damaged"))
    both_approve(stage)
    stage.demo.seller_erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=BILL, amount=Money(1_00), reference_no="TEST-CHANGE"
    )

    stage.demo.step()

    # The list reads as handed over, with the whole bill still unpaid.
    expect(listed).to_contain_text(words("en", "w_people_title"))
    expect(listed).to_contain_text("₹47,999")
    expect(listed).not_to_contain_text(words("en", "w_reason_damaged"))
    for page, other in ((kiran, "Anand Stores"), (meera, "Kiran Traders")):
        expect(page.locator(".next h2")).to_have_text(words("en", "w_people_title"))
        expect(page.locator(".next")).to_contain_text(words("en", "w_people_text", company=other))
        expect(page.locator("header .turn")).to_have_text(words("en", "w_turn_you"))
        expect(page.locator(_BUTTONS)).to_have_count(0)
    assert stage.demo.razorpay.link_count == 0


def test_nothing_to_pay_is_recorded_and_closed_without_a_payment_link(stage):
    offer = stage.demo.services.agreements.offer(SELLER_101, NOTHING_LEFT)
    kiran, meera = pair(stage)
    expect(meera.locator(".next h2")).to_have_text(words("en", "w_ask_zero"))

    for page in (meera, kiran):
        page.locator('[data-focus="approve"]').click()
        expect(page.locator('[data-focus="approve"]')).to_have_count(0)
    settlement = stage.demo.services.settlement
    stage.step_until(lambda: settlement.view(SELLER_101).state is CaseState.PAID_PENDING_POSTING)

    expect(kiran.locator(".next h2")).to_have_text(words("en", "w_nothing_due"))
    expect(kiran.locator('[data-focus="close"]')).to_have_text(
        words("en", "w_close", amount="₹48,000")
    )
    expect(meera.locator(".next h2")).to_have_text(words("en", "w_nothing_due_buyer"))
    expect(meera.locator(_BUTTONS)).to_have_count(0)

    kiran.locator('[data-focus="close"]').click()

    for page in (kiran, meera):
        expect(page.locator(".settled h2")).to_have_text(words("en", "w_settled", bill=BILL))
    assert stage.demo.razorpay.link_count == 0
    for erp in (stage.demo.seller_erp, stage.demo.buyer_erp):
        _, entries = erp.invoice_snapshot(BILL)
        assert sorted(entry.amount for entry in entries) == [
            offer.terms.taken_off,
            offer.terms.paid_earlier,
        ]


def test_close_that_failed_can_be_pressed_again_and_records_once(stage):
    stage.step_until(lambda: stage.offer() is not None)
    kiran, meera = pair(stage)
    both_approve(stage)
    stage.step_until(lambda: stage.demo.razorpay.link_count == 1)
    link = stage.demo.razorpay.fetch_by_reference_id(f"{BILL}-1")
    stage.demo.razorpay.simulate_customer_payment(link.id, link.amount)
    stage.demo.step()
    stage.demo.buyer_erp.inject_fault("record_credit", Fault.FAIL_BEFORE_APPLY)
    close = kiran.locator('[data-focus="close"]')

    close.click()

    expect(kiran.locator(".room .notice")).to_have_text(words("en", "w_err_try_again"))
    expect(close).to_have_text(words("en", "w_close", amount="₹15,000"))
    expect(close).not_to_have_attribute("aria-disabled", "true")
    expect(meera.locator(".next")).to_contain_text(
        words("en", "w_waiting_close", company="Kiran Traders")
    )

    close.click()

    for page in (kiran, meera):
        expect(page.locator(".settled h2")).to_have_text(words("en", "w_settled", bill=BILL))
    expect(kiran.locator(".room .notice")).to_have_count(0)
    for erp in (stage.demo.seller_erp, stage.demo.buyer_erp):
        assert len(erp.invoice_snapshot(BILL)[1]) == 3
    # The only error in the console is the failed press itself.
    assert [error for error in stage.errors if "503" not in error] == []
