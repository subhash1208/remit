"""While another bill loads, nothing typed or pressed can reach the one left behind."""

from playwright.sync_api import expect

from browser.stage import LAPTOP, Hold, tab_key, words

ROOM = '[data-focus="say-room"]'
MINE = '[data-focus="say-private"]'
_APPROVE = '[data-focus="approve"]'
_OF_THE_BILL = (ROOM, MINE, "#limit", _APPROVE, '[data-focus="leave"]', ".next", ".room header")
_FOCUS = "document.activeElement.dataset.focus ?? document.activeElement.tagName"
_DRAFTS = ((ROOM, "for 101 only"), (MINE, "private for 101"), ("#limit", "14321"))
_WRITES = ("/messages", "/limit", "/approve", "/reject", "/close")


def kiran_with_drafts(stage):
    """Kiran on a laptop, an offer open on bill 101 and something typed into each of its boxes."""
    stage.step_until(lambda: stage.offer() is not None)
    page = stage.join("kiran", page=stage.page(**LAPTOP))
    expect(page.locator(_APPROVE)).to_be_visible()
    for selector, text in _DRAFTS:
        page.locator(selector).fill(text)
    return page


def point_on(button):
    """Where a press lands on `button` now."""
    button.scroll_into_view_if_needed()
    box = button.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    assert button.evaluate("(n, p) => n.contains(document.elementFromPoint(...p))", [x, y])
    return x, y


def open_bill(page, bill):
    page.locator(f'.bills [data-focus="{bill}"]').click()


def assert_drafts_kept(page):
    for selector, text in _DRAFTS:
        expect(page.locator(selector)).to_have_value(text)


def writes(stage):
    return [url for url in stage.requests if url.endswith(_WRITES)]


def test_nothing_reaches_the_bill_left_behind_while_the_next_one_loads(stage):
    page = kiran_with_drafts(stage)
    presses = [point_on(page.locator(s)) for s in (_APPROVE, ".room .composer button")]
    snapshot = Hold(page, "**/api/bills/102")

    open_bill(page, "102")

    expect(page.locator(".room .wait")).to_be_visible()
    expect(page.locator(".mine .wait")).to_be_visible()
    for selector in _OF_THE_BILL:
        expect(page.locator(selector)).to_be_hidden()
    for x, y in presses:
        page.mouse.click(x, y)
    page.keyboard.type("typed while loading")
    page.keyboard.press("Enter")
    reached = set()
    for _ in range(25):
        page.keyboard.press(tab_key(page))
        reached.add(page.evaluate(_FOCUS))
    assert "102" in reached  # Tab does still walk the list
    assert not reached & {"say-room", "say-private", "limit", "approve", "reject", "leave"}

    open_bill(page, "101")
    assert_drafts_kept(page)

    # A click that leaves the focus in the box, as Safari's does, must not carry it over.
    page.locator(ROOM).focus()
    # Read in the same script: Chromium would tidy the focus itself before a second one.
    left = page.evaluate(
        f"""(document.querySelector('.bills [data-focus="102"]').click(), {_FOCUS})"""
    )
    assert left == "BODY"
    snapshot.release()

    expect(page.locator(".room header h1")).to_contain_text("102")
    expect(page.locator(ROOM)).to_have_value("")
    assert page.evaluate(_FOCUS) == "BODY"
    assert writes(stage) == []


def test_without_a_connection_the_list_works_and_the_first_bills_drafts_are_kept(stage):
    page = kiran_with_drafts(stage)
    press = point_on(page.locator(_APPROVE))
    page.context.set_offline(True)

    open_bill(page, "102")

    expect(page.locator(".room .wait")).to_be_visible()
    expect(page.locator(".banner")).to_have_text(words("en", "w_reconnecting"))
    for selector in _OF_THE_BILL:
        expect(page.locator(selector)).to_be_hidden()
    page.mouse.click(*press)
    page.keyboard.type("typed while offline")
    page.keyboard.press("Enter")

    open_bill(page, "101")
    assert_drafts_kept(page)
    open_bill(page, "103")
    expect(page.locator(ROOM)).to_be_hidden()
    expect(page.locator('.bills [data-focus="103"]')).to_have_attribute("aria-current", "true")

    page.context.set_offline(False)

    expect(page.locator(".room header h1")).to_contain_text("103")
    expect(page.locator(ROOM)).to_have_value("")
    open_bill(page, "101")
    assert_drafts_kept(page)
    assert writes(stage) == []
