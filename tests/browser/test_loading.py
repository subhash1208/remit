"""A first load that failed, and how many live streams a page holds."""

import pytest
from demo_stage import SELLER_101
from playwright.sync_api import expect

from browser.stage import LAPTOP, PHONE, words
from remit.rooms import Channel

_COUNT_STREAMS = """
window.streams = [];
window.EventSource = class extends EventSource {
  constructor(address) { super(address); window.streams.push(this); }
};
"""
# The bill of every stream made, and how many of them are still open.
_STREAMS = """[window.streams.map((s) => new URL(s.url).pathname.split('/')[3]),
  window.streams.filter((s) => s.readyState !== EventSource.CLOSED).length]"""


def watched(stage, person, options=PHONE):
    """A signed-in page whose live streams are counted."""
    page = stage.page(**options)
    page.add_init_script(_COUNT_STREAMS)
    return stage.join(person, page=page)


def assert_arrives_live(stage, page, text):
    stage.demo.services.rooms.post(SELLER_101, Channel.ROOM, text)
    expect(page.locator(".room .bubble").filter(has_text=text)).to_have_count(1)


def test_could_not_load_screen_changes_language_then_recovers_and_goes_live(stage):
    page = watched(stage, "meera")
    page.route("**/api/me", lambda route: route.fulfill(status=500, body='{"error":"server"}'))
    page.reload()
    alert = page.get_by_role("alert")
    expect(alert).to_have_text(words("en", "w_err_try_again"))

    for lang, name in (("te", "తెలుగు"), ("hi", "हिन्दी")):
        page.get_by_role("button", name=name).click()
        expect(alert).to_have_text(words(lang, "w_err_try_again"))
        expect(page.locator("html")).to_have_attribute("lang", lang)
    # Nobody is known to be signed in here, so the press has nothing to save.
    assert [url for url in stage.requests if url.endswith("/api/me/language")][1:] == []

    page.unroute("**/api/me")

    expect(page.locator(".shell")).to_be_visible(timeout=10_000)
    assert_arrives_live(stage, page, "after the retry")
    assert page.evaluate(_STREAMS) == [["101"], 1]


@pytest.mark.parametrize("address", ["**/api/bills", "**/api/bills/101"], ids=["list", "bill"])
def test_updates_are_live_after_a_first_load_that_failed_and_was_retried(stage, address):
    page = watched(stage, "meera")
    failed = []

    def fail_once(route):
        if failed:
            route.continue_()
        else:
            failed.append(True)
            route.fulfill(status=503, body='{"error":"try_again"}')

    page.route(address, fail_once)
    page.reload()

    expect(page.locator(".shell")).to_be_visible(timeout=10_000)
    assert failed
    assert_arrives_live(stage, page, "after the retry")
    assert page.evaluate(_STREAMS) == [["101"], 1]


def test_exactly_one_stream_is_open_before_and_after_switching_bills(stage):
    page = watched(stage, "kiran", LAPTOP)
    assert_arrives_live(stage, page, "before switching")
    assert page.evaluate(_STREAMS) == [["101"], 1]

    for bill in ("102", "102", "101"):
        page.locator(f'.bills [data-focus="{bill}"]').click()
        expect(page.locator(".room header h1")).to_contain_text(bill)

    assert_arrives_live(stage, page, "after switching")
    assert page.evaluate(_STREAMS) == [["101", "102", "101"], 1]
    page.locator('[data-focus="leave"]').click()
    expect(page.locator("h1")).to_have_text(words("en", "w_new_link_title"))
    assert page.evaluate(_STREAMS)[1] == 0
