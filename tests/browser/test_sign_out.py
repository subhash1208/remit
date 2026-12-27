"""After signing out nothing private is left on the device's screen, the Back button included."""

import warnings

import pytest
from demo_stage import SELLER_101
from playwright.sync_api import Error, expect

from browser.stage import PHONE, RESTORED, Hold, came_back, engine, held, words

NOTE = "MEERA-PRIVATE-NOTE"
_PRIVATE = (NOTE, "UTR-DEMO-0001", "15,000", "Anand Stores", "join#")


@pytest.fixture
def signed_out(stage):
    """Meera pays, so that an earlier page of the app is behind her, then signs out."""
    stage.step_until(lambda: stage.offer() is not None)
    page = stage.page(**PHONE)
    page.add_init_script(RESTORED)
    stage.join("meera", page=page)
    stage.demo.services.agreements.approve(SELLER_101, stage.offer().id)
    page.locator('[data-focus="approve"]').click()
    expect(page.locator('[data-focus="approve"]')).to_have_count(0)
    stage.step_until(lambda: stage.demo.razorpay.link_count == 1)
    expect(page.locator('[data-focus="pay"]')).to_be_visible()
    page.locator('[data-focus="tab-mine"]').click()
    page.locator('[data-focus="say-private"]').fill(NOTE)
    page.locator('[data-focus="say-private"]').press("Enter")
    expect(page.locator(".mine .log")).to_contain_text(NOTE)
    page.locator('[data-focus="tab-room"]').click()
    page.locator('[data-focus="pay"]').click()
    page.locator("button.go").click()
    page.wait_for_url(f"{stage.origin}/")
    page.locator('[data-focus="tab-mine"]').click()
    page.locator('[data-focus="leave"]').click()
    expect(page.locator("h1")).to_have_text(words("en", "w_new_link_title"))
    return page


def assert_nothing_private(page):
    content = held(page)
    assert [secret for secret in _PRIVATE if secret in content] == []


def test_signed_out_page_holds_nothing_private_and_back_brings_nothing_back(signed_out):
    assert_nothing_private(signed_out)

    signed_out.go_back(wait_until="commit")
    came_back(signed_out)

    expect(signed_out.locator("h1")).to_have_text(words("en", "w_new_link_title"))
    assert "join" not in signed_out.url
    assert_nothing_private(signed_out)


def test_signing_out_in_one_tab_clears_the_other_even_when_it_cannot_reach_the_server(stage):
    stage.step_until(lambda: stage.offer() is not None)
    first = stage.join("meera")
    second = first.context.new_page()
    second.goto(stage.origin)
    second.locator('[data-focus="tab-mine"]').click()
    second.locator('[data-focus="say-private"]').fill(NOTE)
    second.locator('[data-focus="say-private"]').press("Enter")
    expect(second.locator(".mine .log")).to_contain_text(NOTE)
    # So only the first tab can tell it: it can no longer learn of the sign-out from the server.
    second.route("**/api/**", lambda route: route.abort())

    first.locator('[data-focus="tab-mine"]').click()
    first.locator('[data-focus="leave"]').click()

    expect(second.locator("h1")).to_have_text(words("en", "w_new_link_title"), timeout=3000)
    assert_nothing_private(second)


def test_signing_in_in_one_tab_clears_and_restarts_the_other_drafts_included(stage):
    first = stage.join("meera")
    room = first.locator('[data-focus="say-room"]')
    mine = first.locator('[data-focus="say-private"]')
    room.fill("MEERA-ROOM-DRAFT")
    first.locator('[data-focus="tab-mine"]').click()
    mine.fill(NOTE)

    stage.join("kiran", page=first.context.new_page())

    expect(first.locator(".top")).to_contain_text("Kiran Traders")
    # Both of them are on bill 101, so a kept draft would show up in his boxes.
    expect(room).to_have_value("")
    expect(mine).to_have_value("")
    assert [text for text in ("MEERA-ROOM-DRAFT", NOTE) if text in held(first)] == []

    # A tab that cannot reach the server still drops the person before.
    room.fill("KIRAN-ROOM-DRAFT")
    first.route("**/api/**", lambda route: route.abort())
    stage.join("meera", page=first.context.new_page())
    expect(first.locator("input")).to_have_count(0)
    expect(first.locator("body")).not_to_contain_text("Kiran Traders")

    first.unroute("**/api/**")

    expect(first.locator(".top")).to_contain_text("Anand Stores", timeout=10_000)
    expect(room).to_have_value("")


def test_sign_in_reaches_another_tab_while_the_new_language_is_still_being_saved(stage):
    first = stage.join("meera")
    room = first.locator('[data-focus="say-room"]')
    mine = first.locator('[data-focus="say-private"]')
    room.fill("MEERA-ROOM-DRAFT")
    first.locator('[data-focus="tab-mine"]').click()
    mine.fill(NOTE)
    second = first.context.new_page()
    stage.open_invite(second, "kiran")
    second.locator("#code").fill(stage.code(second))
    saving = Hold(second, "**/api/me/language")
    with second.expect_request("**/api/me/language"):
        second.locator('[data-focus="confirm"]').click()

    expect(first.locator(".top")).to_contain_text("Kiran Traders")
    expect(room).to_have_value("")
    expect(mine).to_have_value("")
    assert [text for text in ("MEERA-ROOM-DRAFT", NOTE) if text in held(first)] == []
    expect(second.locator("#code")).to_be_visible()  # the save has still had no answer

    saving.release()
    expect(second.locator('[data-focus="open"]')).to_be_visible()


def test_back_after_sign_out_without_a_connection_shows_nothing_private(signed_out):
    signed_out.context.set_offline(True)

    # A browser that cannot show the earlier page at all has nothing to leak.
    try:
        signed_out.go_back(wait_until="commit")
    except Error:
        warnings.warn(
            f"{engine(signed_out)}: Back without a connection showed no earlier page at all",
            stacklevel=1,
        )
    else:
        came_back(signed_out)

    expect(signed_out.get_by_text(NOTE)).to_have_count(0, timeout=3000)
