"""The join page: the language it guessed, when it asks for a code and what it says of one."""

import pytest
from playwright.sync_api import expect

from browser.stage import PHONE, wait_until, words

_SENT = words("en", "w_join_sent")


def is_join(response):
    return response.url.endswith("/api/join")


def opened(stage, address=None, **options):
    """A join page that has had its answer about a code."""
    page = stage.page(**PHONE, **options)
    with page.expect_response(is_join):
        page.goto(address or stage.demo.links["meera"])
    return page


def codes_asked(stage):
    return len([url for url in stage.requests if url.endswith("/api/join")])


def codes_sent(stage, page):
    inbox = page.context.new_page()
    inbox.goto(f"{stage.origin}/demo/inbox")
    count = inbox.locator(".row").count()
    inbox.close()
    return count


def test_guessed_language_is_kept_after_joining(stage):
    page = opened(stage, locale="hi-IN")
    expect(page.locator("html")).to_have_attribute("lang", "hi")
    assert page.evaluate("localStorage.length") == 0  # a guess is not kept as a choice

    page.locator("#code").fill(stage.code(page))
    page.locator('[data-focus="confirm"]').click()
    page.locator('[data-focus="open"]').click()
    page.reload()  # the language now comes from what the server saved

    expect(page.locator('[data-focus="tab-mine"]')).to_have_text(words("hi", "w_mine"))
    expect(page.locator("html")).to_have_attribute("lang", "hi")


def test_reload_within_ten_minutes_sends_no_second_code(stage):
    page = stage.page(**PHONE)
    page.clock.install()
    with page.expect_response(is_join):
        page.goto(stage.demo.links["meera"])
    sent = page.get_by_text(_SENT, exact=True)
    expect(sent).to_be_visible()

    page.reload()

    expect(sent).to_be_visible()
    [(_, stored)] = page.evaluate("Object.entries(sessionStorage)")
    assert stored.isdigit()  # the time and four digits standing for the link
    assert page.evaluate("localStorage.length") == 0

    with page.expect_response(is_join):
        page.locator('[data-focus="again"]').click()
    expect(page.get_by_text(words("en", "w_join_new_sent"))).to_be_visible()
    assert codes_asked(stage) == 2  # the reload asked for none
    assert codes_sent(stage, page) == 2

    page.clock.fast_forward("10:01")
    with page.expect_response(is_join):
        page.reload()
    assert codes_asked(stage) == 3  # that code has died, so a new one is asked for


@pytest.mark.parametrize("live_link_first", [False, True], ids=["new tab", "after a live link"])
def test_dead_link_does_not_say_a_code_was_sent(stage, live_link_first):
    dead = f"{stage.origin}/join#nonsense"
    if live_link_first:
        page = opened(stage)
        expect(page.get_by_text(_SENT, exact=True)).to_be_visible()
        with page.expect_response(is_join):
            page.goto(dead)
    else:
        page = opened(stage, dead)

    expect(page.get_by_role("alert")).to_have_text(words("en", "w_err_join"))
    expect(page.get_by_text(_SENT, exact=True)).to_have_count(0)
    assert page.evaluate("sessionStorage.length") == 0
    with page.expect_response(is_join):
        page.locator('[data-focus="again"]').click()
    expect(page.get_by_role("alert")).to_have_text(words("en", "w_err_join"))
    expect(page.get_by_text(_SENT, exact=True)).to_have_count(0)


def test_tab_on_the_join_page_stays_when_another_tab_signs_in(stage):
    page = opened(stage)
    page.locator("#code").fill("123")
    # Added after the app's own listener, so the app has had the message once this has.
    page.evaluate("new BroadcastChannel('remit').onmessage = () => { window.heard = true; }")

    stage.join("kiran", page=page.context.new_page())

    wait_until(page, "window.heard")
    expect(page.locator("#code")).to_have_value("123")
