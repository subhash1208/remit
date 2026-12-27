"""Hindi and Telugu headings hold their font's full height, by the font's own numbers.

Chromium measures a line by the first font named and so cannot see a taller fallback overlap.
"""

import pytest
from playwright.sync_api import expect

# Loaded whole under another name, so that canvas reports this font's ascent and descent.
_SPARE = """async ([file, text]) => {
  const whole = new FontFace('whole', `url(/web/fonts/${file}.woff2)`, { weight: '600' });
  document.fonts.add(await whole.load());
  const canvas = document.createElement('canvas').getContext('2d');
  const found = [];
  for (const [tag, within] of [['h1', 'landing'], ['h1', ''], ['h2', ''], ['h3', '']]) {
    const box = document.createElement('div');
    const heading = document.createElement(tag);
    // An empty inline block sits on the baseline.
    const mark = document.createElement('span');
    mark.style.display = 'inline-block';
    box.className = within;
    heading.append(text, mark);
    box.append(heading);
    document.body.replaceChildren(box);
    await document.fonts.ready;
    canvas.font = `600 ${getComputedStyle(heading).fontSize} whole`;
    const own = canvas.measureText(text);
    const edge = heading.getBoundingClientRect();
    const baseline = mark.getBoundingClientRect().bottom;
    found.push({
      heading: `${within} ${tag}`.trim(),
      above: baseline - own.fontBoundingBoxAscent - edge.top,
      below: edge.bottom - baseline - own.fontBoundingBoxDescent,
    });
  }
  return found;
}"""


@pytest.mark.parametrize(
    ("lang", "font", "text"),
    [("hi", "anek-devanagari", "क्षत्रिय"), ("te", "anek-telugu", "క్షమించు")],
)
def test_headings_leave_their_fonts_full_height(stage, lang, font, text):
    page = stage.page()
    page.goto(stage.origin)
    expect(page.locator("h1")).to_be_visible()  # the app has drawn and will not redraw
    page.locator("html").evaluate("(n, lang) => { n.lang = lang; }", lang)

    found = page.evaluate(_SPARE, [font, text])

    assert [f for f in found if min(f["above"], f["below"]) < -0.5] == []
