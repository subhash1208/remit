"""What the join page keeps on the device: the language chosen and when a code was asked for."""

import re

import pytest
from playwright.sync_api import expect

from browser.stage import NAMES, PHONE, words

_SENT = words("en", "w_join_sent")
_BLOCKED = """for (const name of ['localStorage', 'sessionStorage']) {
  Object.defineProperty(window, name, {
    get() { throw new DOMException('blocked', 'SecurityError'); },
  });
}"""


def is_join(response):
    return response.url.endswith("/api/join")


def open_at(page, address):
    with page.expect_response(is_join):
        page.goto(address)


def finish_join(stage, page):
    page.locator("#code").fill(stage.code(page))
    page.locator('[data-focus="confirm"]').click()
    page.locator('[data-focus="open"]').click()
    expect(page.locator(".shell")).to_be_visible()


def press_telugu(page):
    page.get_by_role("button", name=NAMES["te"], exact=True).click()


@pytest.mark.parametrize("chosen_on", ["join page", "app", "signed-out page"])
def test_chosen_language_is_used_on_joining_again_in_a_browser_set_to_another(stage, chosen_on):
    page = stage.page(**PHONE, locale="hi-IN")
    open_at(page, stage.demo.links["meera"])
    if chosen_on == "join page":
        press_telugu(page)
    finish_join(stage, page)
    if chosen_on == "app":
        page.locator('[data-focus="language"]').select_option("te")
        expect(page.locator("html")).to_have_attribute("lang", "te")
    page.locator('[data-focus="tab-mine"]').click()
    page.locator('[data-focus="leave"]').click()
    expect(page.locator(".brand")).to_have_count(1)  # the signed-out page
    expect(page.locator(".shell")).to_have_count(0)
    if chosen_on == "signed-out page":
        press_telugu(page)

    open_at(page, stage.demo.links["meera"])

    expect(page.locator("html")).to_have_attribute("lang", "te")
    expect(page.locator('[data-focus="confirm"]')).to_have_text(words("te", "w_join_confirm"))


@pytest.mark.parametrize(("kept", "shown"), [("te", "te"), ("fr", "hi"), ("toString", "hi")])
def test_stored_language_is_used_only_when_the_app_has_it(stage, kept, shown):
    page = stage.page(**PHONE, locale="hi-IN")
    page.add_init_script(f"localStorage.setItem('remit.language', '{kept}')")

    open_at(page, stage.demo.links["meera"])

    expect(page.locator("html")).to_have_attribute("lang", shown)


def assert_only_a_time_and_mark(page, since):
    """Seventeen digits, thirteen of them the time: no room for the invite or the code."""
    [(key, value)] = page.evaluate("Object.entries(sessionStorage)")
    assert key == "remit.code-asked"
    assert re.fullmatch(r"[0-9]{17}", value), value
    assert since <= int(value[:-4]) <= page.evaluate("Date.now()")
    assert page.evaluate("localStorage.length") == 0


def test_another_invite_in_the_same_tab_sends_a_code_and_a_reload_of_it_does_not(stage):
    page = stage.page(**PHONE)
    page.clock.install()
    asked = []  # the invite of every code asked for

    def answer(route):
        asked.append(route.request.post_data_json["invite"])
        route.fulfill(status=200, body="{}")

    # Fixed invites, as two random ones share their four digits once in ten thousand runs.
    page.route("**/api/join", answer)
    sent = page.get_by_text(_SENT, exact=True)

    for invite in ("invite-one", "invite-two"):
        page.goto(f"{stage.origin}/demo/inbox")  # away, so the next link is not a `#` change
        since = page.evaluate("Date.now()")
        open_at(page, f"{stage.origin}/join#{invite}")
        expect(sent).to_be_visible()
        assert_only_a_time_and_mark(page, since)

        page.reload()
        expect(sent).to_be_visible()

        page.locator("#code").fill("654321")
        page.locator('[data-focus="confirm"]').click()  # refused: the server knows no such link
        expect(page.get_by_role("alert")).to_have_text(words("en", "w_err_join"))
        assert_only_a_time_and_mark(page, since)

    assert asked == ["invite-one", "invite-two"]


def test_join_page_works_when_storage_throws(stage):
    page = stage.page(**PHONE, locale="hi-IN")
    page.add_init_script(_BLOCKED)
    open_at(page, stage.demo.links["meera"])
    for name in ("localStorage", "sessionStorage"):
        thrown = page.evaluate(f"(() => {{ try {{ {name}; }} catch (e) {{ return e.name; }} }})()")
        assert thrown == "SecurityError"
    expect(page.locator("html")).to_have_attribute("lang", "hi")
    expect(page.get_by_text(words("hi", "w_join_sent"), exact=True)).to_be_visible()

    open_at(page, stage.demo.links["kiran"])  # pasted into the open tab, so only `#` changes
    press_telugu(page)
    expect(page.locator("html")).to_have_attribute("lang", "te")
    finish_join(stage, page)

    expect(page.locator(".top")).to_contain_text("Kiran Traders")
    expect(page.locator("html")).to_have_attribute("lang", "te")
    assert stage.errors == []
