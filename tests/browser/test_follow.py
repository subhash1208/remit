"""The page's live stream: every retry is its own, whatever the browser would have done."""

import pytest

# An EventSource that never retries by itself and counts how many are open at once.
_STAND_IN = """
window.sources = [];
window.mostOpen = 0;
window.EventSource = class {
  static CLOSED = 2;
  constructor() {
    this.readyState = 0;
    window.sources.push(this);
    window.mostOpen = Math.max(window.mostOpen, window.sources.filter((s) => !s.readyState).length);
  }
  close() { this.readyState = 2; }
};
"""
_FOLLOW = """async () => {
  const { follow } = await import('/web/lib.js');
  window.changes = 0;
  window.warned = [];
  window.stream = follow('/stream', () => { window.changes += 1; }, (lost) => warned.push(lost));
}"""
_FAIL = """(state) => {
  const source = window.sources.at(-1);
  source.readyState = state;
  source.onerror();
}"""
CONNECTING, CLOSED = 0, 2


@pytest.fixture
def page(stage):
    page = stage.page()
    page.add_init_script(_STAND_IN)
    page.clock.install(time=0)
    page.goto(stage.origin)
    page.clock.pause_at(60_000)  # from here time moves only when a test moves it
    page.evaluate(_FOLLOW)
    return page


def made(page):
    return page.evaluate("window.sources.length")


# A dropped stream, which a browser would retry at its own pace, and a refused one.
@pytest.mark.parametrize(("state", "looks"), [(CONNECTING, 0), (CLOSED, 4)])
def test_follow_repeated_failures_reopen_after_three_seconds_and_warn_once(page, state, looks):
    for opened in range(1, 5):
        page.evaluate(_FAIL, state)
        page.clock.run_for(2999)
        assert made(page) == opened
        page.clock.run_for(1)
        assert made(page) == opened + 1

    assert page.evaluate("window.mostOpen") == 1
    assert page.evaluate("window.warned") == [True]  # not one for each failure
    assert page.evaluate("window.changes") == looks  # only a refusal is worth a look

    page.evaluate("window.sources.at(-1).onopen()")
    assert page.evaluate("window.warned") == [True, False]


def test_follow_open_while_a_retry_waits_leaves_one_stream_and_no_second_retry(page):
    page.evaluate(_FAIL, CONNECTING)
    page.evaluate("window.stream.open()")  # as when the phone says it is online again

    page.clock.run_for(10_000)

    assert made(page) == 2
    assert page.evaluate("window.mostOpen") == 1


def test_follow_stop_after_a_failure_neither_reopens_nor_warns(page):
    page.evaluate(_FAIL, CONNECTING)
    page.evaluate("window.stream.stop()")

    page.clock.run_for(60_000)

    assert made(page) == 1
    assert page.evaluate("window.warned") == []
