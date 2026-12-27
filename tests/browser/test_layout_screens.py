"""Layout of the screens the journey never reaches: escalated, signed out and dead links."""

from datetime import timedelta

import pytest
from demo_stage import BILL, SELLER_101
from playwright.sync_api import expect

from browser.stage import LAPTOP, NAMES, words
from remit.agreement import Member, Role, Side
from remit.erp import Principal
from remit.money import Money

BUYER_101 = Member(BILL, Side.BUYER, Role.OWNER, "meera")


def agree(stage):
    stage.step_until(lambda: stage.offer() is not None)
    for member in (SELLER_101, BUYER_101):
        stage.demo.services.agreements.approve(member, stage.offer().id)


def assert_sound(stage):
    assert not stage.layout, "\n" + "\n".join(stage.layout)


@pytest.mark.parametrize("lang", ["en", "hi", "te"])
def test_escalated_screens_fit_every_width(stage, lang):
    agree(stage)
    stage.demo.seller_erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=BILL, amount=Money(1_00), reference_no="TEST-CHANGE"
    )
    stage.demo.step()
    kiran = stage.join("kiran", lang, page=stage.page(**LAPTOP))
    meera = stage.join("meera", lang)

    for page, who in ((kiran, "kiran"), (meera, "meera")):
        expect(page.locator(".next h2")).to_have_text(words(lang, "w_people_title"))
        stage.look(page, "escalated", who, lang, view="room")
    stage.look(kiran, "escalated-bills", "kiran", lang, view="bills")

    assert_sound(stage)


@pytest.mark.parametrize("lang", ["en", "hi", "te"])
def test_signed_out_and_dead_link_screens_fit_every_width(stage, lang):
    page = stage.join("meera", lang)
    page.locator('[data-focus="tab-mine"]').click()
    page.locator('[data-focus="leave"]').click()
    expect(page.locator("h1")).to_have_text(words(lang, "w_new_link_title"))
    stage.look(page, "signed-out", "meera", lang)

    visitor = stage.page()
    visitor.goto(f"{stage.origin}/join#no-such-invite")
    visitor.get_by_role("button", name=NAMES[lang], exact=True).click()
    expect(visitor.get_by_role("alert")).to_have_text(words(lang, "w_err_join"))
    stage.look(visitor, "dead-invite", "visitor", lang)

    assert_sound(stage)


def test_payment_page_of_an_expired_link_fits_every_width(stage):
    agree(stage)
    stage.step_until(lambda: stage.demo.razorpay.link_count == 1)
    link = stage.demo.razorpay.fetch_by_reference_id(f"{BILL}-1")
    stage.clock.now += timedelta(days=7)
    page = stage.page()

    page.goto(f"{stage.origin}{link.short_url}")

    expect(page.locator(".sheet")).to_contain_text("This link is no longer open.")
    expect(page.locator("button")).to_have_count(0)
    stage.look(page, "dead-paylink", "meera", "en")
    assert_sound(stage)
