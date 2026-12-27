"""A phone that loses its connection catches up by itself."""

from demo_stage import SELLER_101
from playwright.sync_api import expect

from browser.stage import words
from remit.rooms import Channel


def say(stage, text):
    stage.demo.services.rooms.post(SELLER_101, Channel.ROOM, text)


def test_offline_phone_says_so_keeps_the_draft_and_catches_up(stage):
    page = stage.join("meera")
    banner = page.locator(".banner")
    box = page.locator('[data-focus="say-room"]')

    page.context.set_offline(True)
    expect(banner).to_have_text(words("en", "w_reconnecting"))
    say(stage, "Sent while you were away")
    box.fill("my unsent reply")
    box.press("Enter")
    expect(page.locator(".room .notice")).to_have_text(words("en", "w_err_offline"))
    expect(page.get_by_text("Sent while you were away")).to_have_count(0)

    page.context.set_offline(False)

    expect(page.get_by_text("Sent while you were away")).to_be_visible()
    expect(banner).to_have_text("")
    expect(box).to_have_value("my unsent reply")


def test_dropped_line_is_reported_and_reconnected_without_a_reload(stage):
    page = stage.join("meera")
    page.evaluate("window.notReloaded = true")
    banner = page.locator(".banner")

    stage.stop_server()
    # The page waits five seconds before it calls a dropped stream lost.
    expect(banner).to_have_text(words("en", "w_reconnecting"), timeout=10_000)
    say(stage, "Sent while the line was down")
    stage.serve()

    expect(page.get_by_text("Sent while the line was down")).to_be_visible(timeout=10_000)
    expect(banner).to_have_text("")
    assert page.evaluate("window.notReloaded")
