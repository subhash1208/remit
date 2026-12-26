"""The stand-in payment page: coming back from it signed in, and how it writes money."""

import pytest
from demo_stage import BILL, SELLER_101
from playwright.sync_api import expect

from browser.stage import words
from remit.agreement import Member, Role, Side
from remit.demo import _rupees
from remit.money import Money
from remit.rooms import Channel

BUYER_101 = Member(BILL, Side.BUYER, Role.OWNER, "meera")
_PAY = '[data-focus="pay"]'
_RESTORED = "addEventListener('pageshow', (e) => { window.restored = e.persisted; })"


@pytest.fixture
def on_pay_page(stage):
    """Meera has pressed Pay and is looking at the payment page."""
    stage.step_until(lambda: stage.offer() is not None)
    for member in (SELLER_101, BUYER_101):
        stage.demo.services.agreements.approve(member, stage.offer().id)
    stage.step_until(lambda: stage.demo.razorpay.link_count == 1)
    page = stage.join("meera")
    page.context.add_init_script(_RESTORED)
    page.reload()
    page.locator(_PAY).click()
    expect(page.locator("button.go")).to_be_visible()
    return page


def assert_bill_is_back_and_live(stage, page):
    expect(page.locator(_PAY)).to_have_text(words("en", "w_pay", amount="₹15,000"), timeout=10_000)
    # Restored from the back/forward cache, as on a phone, not loaded afresh.
    assert page.evaluate("window.restored") is True
    stage.demo.services.rooms.post(SELLER_101, Channel.ROOM, "Said after you came back")
    expect(page.locator(".room .log")).to_contain_text("Said after you came back")
    expect(page.locator(".banner")).to_have_text("")


def test_back_from_the_payment_page_shows_the_bill_again(stage, on_pay_page):
    on_pay_page.go_back(wait_until="commit")

    assert_bill_is_back_and_live(stage, on_pay_page)


def test_back_without_a_connection_says_so_then_recovers_by_itself(stage, on_pay_page):
    on_pay_page.context.set_offline(True)
    on_pay_page.go_back(wait_until="commit")
    expect(on_pay_page.get_by_role("alert")).to_have_text(words("en", "w_err_offline"))

    on_pay_page.context.set_offline(False)

    assert_bill_is_back_and_live(stage, on_pay_page)


def test_payment_page_writes_amounts_as_the_app_does(stage):
    paise = [0, 1, 10, 99, 100, 101, 999_99, 1_000_00, 99_999_00, 1_00_000_00, 12_34_567_05]
    paise.append(1_00_00_000_00)
    page = stage.page()
    page.goto(f"{stage.origin}/demo/inbox")

    shown = page.evaluate(
        "async (values) => values.map((await import('/web/lib.js')).money)", paise
    )

    assert shown == [_rupees(Money(value)) for value in paise]
