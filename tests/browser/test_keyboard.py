"""Keyboard alone, and what an update must not take away from the person using the page."""

from demo_stage import SELLER_101
from playwright.sync_api import expect

from browser.stage import LAPTOP, tab_key, words
from remit.agreement import Side
from remit.rooms import Channel

_FOCUSED = "(n) => n === document.activeElement"


def tab_to(page, selector, most=40):
    target = page.locator(selector)
    expect(target).to_be_visible()
    for _ in range(most):
        if target.evaluate(_FOCUSED):
            assert target.evaluate("(n) => getComputedStyle(n).outlineStyle") != "none"
            return
        page.keyboard.press(tab_key(page))
    raise AssertionError(f"Tab never reached {selector}")


def test_keyboard_alone_can_join_approve_and_send_a_message(stage):
    stage.step_until(lambda: stage.offer() is not None)
    page = stage.page(**LAPTOP)
    with page.expect_response(lambda r: r.url.endswith("/api/join")):
        page.goto(stage.demo.links["kiran"])
    code = stage.code(page)

    tab_to(page, "#code")
    page.keyboard.type(code)
    page.keyboard.press("Enter")
    tab_to(page, '[data-focus="open"]')
    page.keyboard.press("Enter")

    tab_to(page, '[data-focus="approve"]')
    page.keyboard.press("Enter")
    expect(page.locator(".next")).to_contain_text(
        words("en", "w_wait_approval", company="Anand Stores")
    )
    assert stage.offer().approved_by == {Side.SELLER}

    tab_to(page, '[data-focus="say-room"]')
    page.keyboard.type("Sent without a mouse")
    page.keyboard.press("Enter")
    expect(page.locator(".room .log")).to_contain_text("Sent without a mouse")
    expect(page.locator('[data-focus="say-room"]')).to_be_focused()
    expect(page.locator('[data-focus="say-room"]')).to_have_value("")


def test_new_message_keeps_focus_draft_and_scroll_and_is_announced(stage):
    page = stage.join("meera")
    rooms = stage.demo.services.rooms
    for number in range(20):
        rooms.post(SELLER_101, Channel.ROOM, f"Line {number}")
    expect(page.locator(".room .message")).to_have_count(20)
    box = page.locator('[data-focus="say-room"]')
    box.click()
    page.keyboard.type("half written")
    page.keyboard.press("ArrowLeft")
    log = page.locator(".room .log")
    log.evaluate(
        "(n) => new Promise((done) => {"
        " n.addEventListener('scroll', done, {once: true}); n.scrollTop = 40; })"
    )
    log.evaluate("(n) => { n.querySelector('.message').dataset.seen = 'yes'; }")

    rooms.post(SELLER_101, Channel.ROOM, "Fresh news")

    expect(page.locator('.room [aria-live="polite"] .message').last).to_contain_text("Fresh news")
    expect(box).to_be_focused()
    expect(box).to_have_value("half written")
    assert box.evaluate("(n) => n.selectionStart") == len("half written") - 1
    assert log.evaluate("(n) => n.scrollTop") == 40
    # Old messages stay as they were, so a screen reader hears only the new one.
    expect(log.locator(".message").first).to_have_attribute("data-seen", "yes")


def test_redrawn_next_step_keeps_the_focus_on_its_button(stage):
    stage.step_until(lambda: stage.offer() is not None)
    page = stage.join("meera")
    agreements = stage.demo.services.agreements
    approve = page.locator('[data-focus="approve"]')
    approve.focus()

    agreements.approve(SELLER_101, stage.offer().id)

    expect(page.locator(".next")).to_contain_text(
        words("en", "w_other_approved", company="Kiran Traders")
    )
    expect(approve).to_be_focused()


def test_focus_is_not_dropped_when_its_button_goes_away(stage):
    stage.step_until(lambda: stage.offer() is not None)
    page = stage.join("meera")
    page.locator('[data-focus="approve"]').focus()

    stage.demo.services.agreements.reject(SELLER_101, stage.offer().id)

    expect(page.locator('[data-focus="approve"]')).to_have_count(0)
    assert page.evaluate("document.activeElement !== document.body")
