"""Double presses, offers that no longer hold, HTML in words and reduced motion."""

from datetime import timedelta

from demo_stage import BILL, SELLER_101
from playwright.sync_api import expect

from browser.stage import PHONE, words
from remit.agreement import EventKind, Side, Terms
from remit.erp import Principal
from remit.money import Money

_APPROVE = '[data-focus="approve"]'
_MOVING = """() => [...document.querySelectorAll('*')].filter((n) => {
  const s = getComputedStyle(n);
  return s.animationName !== 'none' || s.scrollBehavior === 'smooth'
    || s.transitionDuration.split(', ').some((d) => d !== '0s');
}).map((n) => n.outerHTML.slice(0, 80))"""


def approvals(stage):
    history = stage.demo.services.agreements.history(SELLER_101)
    return [event.side for event in history if event.kind is EventKind.APPROVED]


def test_double_press_sends_one_approval(stage):
    stage.step_until(lambda: stage.offer() is not None)
    page = stage.join("meera")
    held = []
    page.route("**/approve", held.append)
    button = page.locator(_APPROVE)
    button.scroll_into_view_if_needed()
    box = button.bounding_box()
    centre = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

    with page.expect_request("**/approve"):
        page.mouse.click(*centre)
        page.mouse.click(*centre)
    expect(button).to_have_attribute("aria-disabled", "true")
    button.press("Enter")
    assert len(held) == 1
    held[0].continue_()

    expect(page.locator(".next")).to_contain_text(
        words("en", "w_wait_approval", company="Kiran Traders")
    )
    assert approvals(stage) == [Side.BUYER]
    assert len([url for url in stage.requests if url.endswith("/approve")]) == 1


def test_offer_running_out_is_explained_without_any_press(stage):
    stage.step_until(lambda: stage.offer() is not None)
    stage.clock.now += timedelta(days=6)  # the offer lasts seven, so does a session
    page = stage.page(**PHONE)
    page.clock.install(time=stage.clock.now)
    stage.join("meera", page=page)
    expect(page.locator(_APPROVE)).to_be_visible()

    stage.clock.now += timedelta(days=1, seconds=1)
    page.clock.fast_forward(86_401_000)

    expect(page.locator(_APPROVE)).to_have_count(0)
    expect(page.get_by_text(words("en", "w_expired"), exact=True)).to_have_count(1)


def test_approving_an_offer_that_ran_out_is_explained_in_one_sentence(stage):
    stage.step_until(lambda: stage.offer() is not None)
    stage.clock.now += timedelta(days=6)
    page = stage.join("meera")
    expect(page.locator(_APPROVE)).to_be_visible()
    stage.clock.now += timedelta(days=1, seconds=1)

    page.locator(_APPROVE).click()

    expect(page.locator(_APPROVE)).to_have_count(0)  # the snapshot was read again
    assert approvals(stage) == []
    expect(page.get_by_text(words("en", "w_expired"), exact=True)).to_have_count(1)


def test_approving_after_the_bill_changed_is_explained_and_reloads(stage):
    stage.step_until(lambda: stage.offer() is not None)
    page = stage.join("meera")
    expect(page.locator(_APPROVE)).to_be_visible()
    stage.demo.seller_erp.record_payment(
        Principal.AGENT_POSTER, invoice_id=BILL, amount=Money(1_00), reference_no="TEST-CHANGE"
    )

    page.locator(_APPROVE).click()

    expect(page.get_by_text(words("en", "w_err_bill_changed"), exact=True)).to_have_count(1)
    expect(page.locator(".legend .left strong")).to_have_text("₹47,999")
    expect(page.locator(_APPROVE)).to_have_count(0)
    expect(page.locator('[data-focus="reject"]')).to_have_count(0)
    assert approvals(stage) == []

    terms = Terms(taken_off=Money(999_00), reason="Damaged")
    stage.demo.services.agreements.offer(SELLER_101, terms)

    expect(page.locator(_APPROVE)).to_have_text(words("en", "w_approve", amount="₹47,000"))
    expect(page.locator('[data-focus="reject"]')).to_have_count(1)
    expect(page.get_by_text(words("en", "w_err_bill_changed"), exact=True)).to_have_count(0)
    page.locator(_APPROVE).click()
    expect(page.locator(".next")).to_contain_text(
        words("en", "w_wait_approval", company="Kiran Traders")
    )
    assert approvals(stage) == [Side.BUYER]


def test_html_in_a_message_or_reason_is_shown_as_text(stage):
    text = '<img src=x onerror="window.pwned=1"><b>bold</b>'
    terms = Terms(Money(0), "", Money(1_000_00), text)
    stage.demo.services.agreements.offer(SELLER_101, terms)
    page = stage.join("meera")

    page.locator('[data-focus="say-room"]').fill(text)
    page.locator('[data-focus="say-room"]').press("Enter")

    expect(page.locator(".room .bubble").last).to_have_text(text)
    expect(page.locator(".next")).to_contain_text(text)
    assert page.locator(".log img, .log b, .next img, .next b").count() == 0
    assert page.evaluate("window.pwned === undefined")


def test_reduced_motion_leaves_nothing_moving(stage):
    stage.step_until(lambda: stage.offer() is not None)
    page = stage.page(**PHONE, reduced_motion="reduce")
    with page.expect_response(lambda r: r.url.endswith("/api/join")):
        page.goto(stage.demo.links["meera"])
    assert page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches")
    assert page.evaluate(_MOVING) == []

    page.locator("#code").fill(stage.code(page))
    page.locator('[data-focus="confirm"]').click()
    page.locator('[data-focus="open"]').click()

    expect(page.locator(_APPROVE)).to_be_visible()
    assert page.evaluate(_MOVING) == []
    assert page.evaluate("document.getAnimations().length") == 0
