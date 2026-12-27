"""The demo's own two pages: the inbox of one-time codes and the stand-in payment page."""

import logging
from datetime import timedelta
from html.parser import HTMLParser

import pytest
from demo_stage import browser, inbox_codes, invite_of, issue_link, new_demo
from hypothesis import given
from hypothesis import strategies as st

from remit.demo import _rupees
from remit.money import Money

HEADERS = {
    "content-security-policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self';"
        " frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
}


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.inline = ""
        self._in_script = False
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self._in_script = tag == "script"

    def handle_endtag(self, tag):
        self._in_script = False

    def handle_data(self, data):
        if self._in_script:
            self.inline += data.strip()


def assert_safe_page(response):
    """The security headers, and nothing the content policy would block."""
    for name, value in HEADERS.items():
        assert response.headers[name] == value
    page = Page(response.text)
    assert page.inline == ""
    for tag, attrs in page.tags:
        assert tag != "style"
        assert not [name for name in attrs if name == "style" or name.startswith("on")]
        assert tag != "script" or attrs.get("src")
    return page


@pytest.fixture
def demo(tmp_path, clock):
    return new_demo(tmp_path / "demo", clock)


def payments(demo, pay_url):
    return demo.razorpay.fetch(pay_url.rsplit("/", 1)[1]).payments


def test_inbox_shows_codes_newest_first_without_a_session(demo, caplog):
    caplog.set_level(logging.DEBUG)
    visitor = browser(demo)
    assert inbox_codes(visitor) == []

    kiran = invite_of(demo, "kiran")
    assert visitor.post("/api/join", json={"invite": kiran}).status_code == 204
    (first,) = inbox_codes(visitor)
    meera = invite_of(demo, "meera")
    assert visitor.post("/api/join", json={"invite": meera}).status_code == 204
    both = inbox_codes(visitor)

    assert both[1:] == [first]
    for invite, code in ((meera, both[0]), (kiran, first)):
        body = {"invite": invite, "code": code}
        assert browser(demo).post("/api/join/confirm", json=body).status_code == 204
    for secret in (kiran, meera, both[0], first):
        assert secret not in caplog.text


def test_inbox_holds_no_link_secret_or_session(demo):
    client = browser(demo)
    invite = invite_of(demo, "kiran")
    client.post("/api/join", json={"invite": invite})
    body = {"invite": invite, "code": inbox_codes(client)[0]}
    assert client.post("/api/join/confirm", json=body).status_code == 204

    response = browser(demo).get("/demo/inbox")

    assert_safe_page(response)
    for person in ("kiran", "meera"):
        assert invite_of(demo, person) not in response.text
    assert client.cookies["remit_session"] not in response.text


def test_pay_page_says_demo_and_posts_from_a_served_script(demo):
    buyer, pay_url = issue_link(demo)

    response = buyer.get(pay_url)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Demo: no real money" in response.text
    page = assert_safe_page(response)
    assert "button" in [tag for tag, _ in page.tags]
    sources = [attrs["src"] for tag, attrs in page.tags if tag == "script"]
    assert sources
    scripts = [buyer.get(source) for source in sources]
    for script in scripts:
        assert script.status_code == 200
        assert script.headers["content-type"].split(";")[0] == "text/javascript"
        assert "innerHTML" not in script.text
    assert any("fetch(" in script.text for script in scripts)
    assert payments(demo, pay_url) == ()  # looking does not pay


def test_pay_twice_takes_one_payment(demo):
    buyer, pay_url = issue_link(demo)

    assert buyer.post(pay_url).is_success
    assert buyer.post(pay_url).status_code < 500
    demo.step()
    assert buyer.post(pay_url).status_code < 500

    (payment,) = payments(demo, pay_url)
    assert payment.amount.paise == 15_000_00
    assert buyer.get(pay_url).status_code == 200


@pytest.mark.parametrize("link_id", ["plink_sim_9999", "%3Cscript%3Ealert(1)%3C%2Fscript%3E"])
def test_pay_unknown_link_is_a_plain_404(demo, link_id):
    buyer, pay_url = issue_link(demo)

    for response in (buyer.get(f"/demo/pay/{link_id}"), buyer.post(f"/demo/pay/{link_id}")):
        assert response.status_code == 404
        assert "<script>alert" not in response.text
    assert payments(demo, pay_url) == ()


def test_pay_expired_link_takes_no_money(demo, clock):
    buyer, pay_url = issue_link(demo)
    clock.now += timedelta(days=7, seconds=1)

    assert buyer.get(pay_url).status_code in (200, 404, 410)
    assert buyer.post(pay_url).status_code in (404, 409, 410)
    assert payments(demo, pay_url) == ()


@pytest.mark.parametrize("origin", [None, "null", "https://evil.example"])
def test_pay_from_another_origin_is_403(demo, origin):
    buyer, pay_url = issue_link(demo)
    del buyer.headers["origin"]
    headers = {} if origin is None else {"origin": origin}

    response = buyer.post(pay_url, headers=headers)

    assert response.status_code == 403
    assert payments(demo, pay_url) == ()


@pytest.mark.parametrize(
    ("paise", "shown"),
    [
        (1, "₹0.01"),
        (100, "₹1"),
        (99_999_00, "₹99,999"),
        (1_00_000_00, "₹1,00,000"),
        (12_34_567_05, "₹12,34,567.05"),
    ],
)
def test_pay_page_shows_rupees_in_indian_grouping(demo, clock, paise, shown):
    link = demo.razorpay.create_link(
        invoice="101",
        seq=9,
        amount=Money(paise),
        customer_name="Anand Stores",
        expire_by=clock.now + timedelta(hours=1),
    )

    text = browser(demo).get(link.short_url).text

    assert f"<strong>{shown}</strong>" in text
    assert f">Pay {shown}</button>" in text


@given(paise=st.integers(0, 2**53 - 1))
def test_rupees_matches_indian_grouping_and_reads_back(paise):
    text = _rupees(Money(paise))
    number, _, fraction = text.removeprefix("₹").partition(".")
    *higher, last = number.split(",")

    assert int("".join([*higher, last]) + (fraction or "00")) == paise
    assert len(fraction) == (2 if paise % 100 else 0)
    # A lone group, or groups of two before a last group of three.
    assert 1 <= len(last) <= 3
    if higher:
        assert len(last) == 3
        assert 1 <= len(higher[0]) <= 2
        assert all(len(group) == 2 for group in higher[1:])
