"""What an update puts on the screen: late items, a sending box and the announced next step."""

from datetime import timedelta

import pytest
from demo_stage import BILL, SELLER_101
from playwright.sync_api import expect

from browser.stage import LAPTOP, Hold, words
from remit.agreement import Member, OverLimitError, Role, Side, Terms
from remit.money import Money
from remit.rooms import Channel

_ROOM = '[data-focus="say-room"]'
_LANGUAGE = '[data-focus="language"]'
_HEAR = """window.heard = []; new MutationObserver(() => window.heard.push(
  document.querySelector('.said').textContent))
  .observe(document.querySelector('.said'), {childList: true})"""
_LIVE_WITH = """(text) => [...document.querySelectorAll(
  '[aria-live], [role=alert], [role=status], [role=log]')]
  .filter((n) => n.textContent.includes(text)).length"""


def test_item_with_an_earlier_time_appears_once_in_its_place(stage):
    page = stage.join("kiran", page=stage.page(**LAPTOP))
    services = stage.demo.services
    start = stage.clock.now
    shown = page.locator(".mine .log .message")

    def note(seconds, text):
        stage.clock.now = start + timedelta(seconds=seconds)
        services.rooms.post(SELLER_101, Channel.PRIVATE, text)

    note(30, "third")
    expect(shown).to_have_text(["Youthird"])
    shown.evaluate("(n) => { n.dataset.seen = 'yes'; }")

    note(10, "first")
    expect(shown).to_have_text(["Youfirst", "Youthird"])
    stage.clock.now = start + timedelta(seconds=20)
    agent = Member(BILL, Side.SELLER, Role.AGENT, "seller-agent")
    with pytest.raises(OverLimitError):
        services.agreements.offer(agent, Terms(taken_off=Money(40_000_00), reason="Damaged"))

    refused = words("en", "w_refused", amount="₹8,000")
    expect(shown).to_have_text(["Youfirst", refused, "Youthird"])
    note(40, "last")
    expect(shown).to_have_text(["Youfirst", refused, "Youthird", "Youlast"])
    # Left as it was, so a screen reader is not told of it again.
    expect(shown.nth(2)).to_have_attribute("data-seen", "yes")
    expect(page.locator(".mine .log .empty")).to_have_count(0)


def test_language_changed_while_sending_leaves_an_empty_box_and_sends_once(stage):
    page = stage.join("kiran", page=stage.page(**LAPTOP))
    box = page.locator(_ROOM)
    sending = Hold(page, "**/messages")
    box.fill("sent once")
    with page.expect_request("**/messages"):
        box.press("Enter")

    page.locator(_LANGUAGE).select_option("hi")
    expect(page.locator("html")).to_have_attribute("lang", "hi")
    expect(box).to_have_value("sent once")
    box.press("Enter")  # the rebuilt box knows the first press is still on its way
    sending.release()

    expect(page.locator(".room .bubble")).to_have_text(["sent once"])
    expect(box).to_have_value("")
    page.locator(_LANGUAGE).select_option("en")
    expect(box).to_have_value("")
    assert len([url for url in stage.requests if url.endswith("/messages")]) == 1
    sent = stage.demo.services.rooms.messages(SELLER_101, Channel.ROOM)
    assert [message.text for message in sent] == ["sent once"]


def test_a_new_next_step_is_announced_once(stage):
    stage.step_until(lambda: stage.offer() is not None)
    page = stage.join("meera")
    rooms = stage.demo.services.rooms
    last = page.locator(".room .bubble").last
    approve = page.locator('[data-focus="approve"]')
    expect(approve).to_be_visible()
    page.evaluate(_HEAR)

    rooms.post(SELLER_101, Channel.ROOM, "news")
    expect(last).to_have_text("news")
    approving = Hold(page, "**/approve")
    approve.click()
    expect(approve).to_have_attribute("aria-disabled", "true")
    assert page.evaluate("window.heard") == []  # redrawn twice, with the same words

    approving.release()
    waiting = words("en", "w_wait_approval", company="Kiran Traders")
    expect(page.locator(".said")).to_contain_text(waiting)
    rooms.post(SELLER_101, Channel.ROOM, "more")
    expect(last).to_have_text("more")

    (heard,) = page.evaluate("window.heard")
    assert waiting in heard
    assert page.evaluate(_LIVE_WITH, waiting) == 1  # no second live region says it too
