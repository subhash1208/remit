"""Bill 101 from joining to closed: Kiran on a laptop, Meera on a phone, in three languages."""

from types import SimpleNamespace

import pytest
from demo_stage import room
from playwright.sync_api import expect

from browser.stage import LAPTOP, PHONE, Stage, words

KIRAN_NOTE = "KIRAN-PRIVATE-NOTE"
MEERA_NOTE = "MEERA-PRIVATE-NOTE"


def send_private(page, text):
    page.locator('[data-focus="say-private"]').fill(text)
    page.locator('[data-focus="say-private"]').press("Enter")
    expect(page.locator(".mine .log")).to_contain_text(text)


def settle_bill(stage, lang):
    """Drive both people through the whole bill, looking at every screen on the way."""
    demo = stage.demo
    kiran, meera = stage.page(**LAPTOP), stage.page(**PHONE)
    addresses = []
    for page, who in ((kiran, "kiran"), (meera, "meera")):
        stage.open_invite(page, who, lang)
        stage.look(page, "join", who, lang)
        page.locator("#code").fill(stage.code(page))
        page.locator('[data-focus="confirm"]').click()
        expect(page.locator('[data-focus="open"]')).to_be_visible()
        addresses.append(page.url)
        stage.look(page, "welcome", who, lang)
        page.locator('[data-focus="open"]').click()
        expect(page.locator(".shell")).to_be_visible()

    kiran.locator("#limit").fill("14321")
    kiran.locator("#limit").press("Enter")
    expect(kiran.locator(".mine")).to_contain_text(words(lang, "w_limit_saved"))
    send_private(kiran, KIRAN_NOTE)
    meera.locator('[data-focus="tab-mine"]').click()
    send_private(meera, MEERA_NOTE)
    meera.locator('[data-focus="tab-room"]').click()

    stage.step_until(lambda: len(room(demo)) >= 2)
    for page, who in ((kiran, "kiran"), (meera, "meera")):
        expect(page.locator(".room .message")).to_have_count(2)
        stage.look(page, "room", who, lang, view="room")

    stage.step_until(lambda: stage.offer() is not None)
    kiran_approve = kiran.locator('[data-focus="approve"]')
    meera_approve = meera.locator('[data-focus="approve"]')
    expect(kiran_approve).to_have_text(words(lang, "w_approve_off", amount="₹3,000"))
    expect(meera_approve).to_have_text(words(lang, "w_approve", amount="₹15,000"))
    expect(kiran.locator(".refused")).to_have_text(words(lang, "w_refused", amount="₹12,000"))
    for page, who in ((kiran, "kiran"), (meera, "meera")):
        stage.look(page, "approve", who, lang, view="room")
        stage.look(page, "mine", who, lang, view="mine")
    stage.look(kiran, "bills", "kiran", lang, view="bills")

    meera_approve.click()
    expect(kiran.locator(".next")).to_contain_text(
        words(lang, "w_other_approved", company="Anand Stores")
    )
    kiran_approve.click()
    expect(meera.locator(".next")).to_contain_text(words(lang, "w_agreed", amount="₹15,000"))
    stage.step_until(lambda: demo.razorpay.link_count == 1)
    pay = meera.locator('[data-focus="pay"]')
    expect(pay).to_have_text(words(lang, "w_pay", amount="₹15,000"))
    expect(kiran.locator(".next")).to_contain_text(
        words(lang, "w_waiting_pay", company="Anand Stores")
    )
    for page, who in ((kiran, "kiran"), (meera, "meera")):
        stage.look(page, "pay", who, lang, view="room")

    pay.click()
    expect(meera.locator("button.go")).to_be_visible()
    link_id = meera.url.rsplit("/", 1)[1]
    # The stand-in payment page is English only.
    stage.look(meera, "paypage", "meera", lang, page_lang="en")
    meera.locator("button.go").click()
    meera.wait_for_url(f"{stage.origin}/")

    demo.step()
    close = kiran.locator('[data-focus="close"]')
    expect(close).to_have_text(words(lang, "w_close", amount="₹15,000"))
    expect(meera.locator(".next")).to_contain_text(words(lang, "w_you_paid", amount="₹15,000"))
    stage.look(kiran, "close", "kiran", lang, view="room")
    stage.look(meera, "paid", "meera", lang, view="room")
    close.click()
    settled = words(lang, "w_settled", bill="101")
    for page, who in ((kiran, "kiran"), (meera, "meera")):
        expect(page.locator(".room .settled h2")).to_have_text(settled)
        stage.look(page, "settled", who, lang, view="room")
        addresses.append(page.url)

    left = [erp.get_invoice("101").outstanding_amount.paise for erp in erps(demo)]
    return SimpleNamespace(
        origin=stage.origin,
        link_id=link_id,
        addresses=addresses,
        left=left,
        layout=stage.layout,
        errors=stage.errors,
        requests=stage.requests,
        held={who: "\n".join(screens) for who, screens in stage.held.items()},
    )


def erps(demo):
    return demo.seller_erp, demo.buyer_erp


@pytest.fixture(scope="module", params=["en", "hi", "te"])
def journey(request, chromium, tmp_path_factory):
    stage = Stage(chromium, tmp_path_factory.mktemp(f"journey-{request.param}"))
    try:
        yield settle_bill(stage, request.param)
    finally:
        stage.close()


def test_bill_101_is_closed_with_nothing_outstanding_in_either_company(journey):
    assert journey.left == [0, 0]


def test_address_bar_never_keeps_the_invite(journey):
    assert journey.addresses == [f"{journey.origin}/"] * 4


def test_no_screen_scrolls_sideways_cuts_text_or_has_small_controls(journey):
    assert not journey.layout, "\n" + "\n".join(journey.layout)


def test_journey_logs_no_console_page_or_csp_error(journey):
    assert not journey.errors, "\n" + "\n".join(sorted(set(journey.errors)))


def test_journey_asks_no_other_host_for_anything(journey):
    assert journey.requests
    assert [url for url in journey.requests if not url.startswith(f"{journey.origin}/")] == []


def test_sellers_screens_never_hold_the_buyers_private_message_or_link(journey):
    held = journey.held["kiran"]

    assert KIRAN_NOTE in held  # what was kept really is the seller's own page
    for secret in (MEERA_NOTE, journey.link_id, "/demo/pay"):
        assert secret not in held


def test_buyers_screens_never_hold_the_sellers_limit_private_message_or_refusal(journey):
    held = journey.held["meera"]

    assert MEERA_NOTE in held
    for secret in (KIRAN_NOTE, "14,321", "14321", "14,000", "12,000", "message refused"):
        assert secret not in held
