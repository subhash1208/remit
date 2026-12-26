"""The layout check itself: a page broken on purpose must be reported, a sound one must not."""

import pytest

from browser.stage import LAYOUT

_SOUND = '<p>Left to pay</p><button style="width:120px;height:48px">Approve</button>'
_BROKEN = {
    "sideways scroll: the page": '<div style="width:500px;height:10px"></div>',
    "control 20x20": '<button style="width:20px;height:20px;padding:0">x</button>',
    "cut-off text": '<div style="width:30px;overflow:hidden;white-space:nowrap">₹15,00,000</div>',
    "word broken": '<div style="width:30px;overflow-wrap:anywhere">₹15,00,000</div>',
    "overlap": '<p style="margin:0">Left to pay</p><p style="margin:-16px 0 0">Taken off</p>',
    "cut-off hint": '<input placeholder="Write to everyone" style="width:50px;height:48px">',
}


@pytest.fixture(scope="module")
def page(chromium):
    context = chromium.new_context(viewport={"width": 360, "height": 740})
    yield context.new_page()
    context.close()


def test_layout_check_says_nothing_about_a_sound_page(page):
    page.set_content(_SOUND)

    assert page.evaluate(LAYOUT, 360) == []


@pytest.mark.parametrize("problem", _BROKEN)
def test_layout_check_reports_each_kind_of_broken_layout(page, problem):
    page.set_content(_BROKEN[problem])

    found = page.evaluate(LAYOUT, 360)

    assert any(line.startswith(problem) for line in found), found


# The app's own rule for the box that only a screen reader is told of.
_UNSEEN = (
    "position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap"
)


@pytest.mark.parametrize(
    ("box", "style", "reported"),
    [
        ("said", _UNSEEN, False),
        ("other", _UNSEEN, True),
        ("said", "width:30px;overflow:hidden;white-space:nowrap", True),
    ],
    ids=["the hidden box", "another box hidden alike", "the box when it can be seen"],
)
def test_layout_check_skips_only_the_hidden_announcement_box(page, box, style, reported):
    page.set_content(f'<div class="{box}" style="{style}">Your turn to answer</div>')

    found = page.evaluate(LAYOUT, 360)

    assert any(line.startswith("cut-off text") for line in found) is reported, found
    assert reported or found == []
