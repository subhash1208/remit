"""The real demo app on a local port, a clock the test owns and watched browser pages."""

import json
import os
import socket
import sys
import threading
import time
import warnings
from datetime import datetime
from pathlib import Path

import uvicorn
from conftest import IST, Clock
from demo_stage import SELLER_101, wait_for
from playwright.sync_api import Error, expect

import remit
from remit.demo import build_demo

SIZES = ((360, 740), (390, 844), (768, 1024), (1360, 800))
LAPTOP = {"viewport": {"width": 1360, "height": 800}}
PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
NAMES = {"en": "English", "hi": "हिन्दी", "te": "తెలుగు"}
WORDS = json.loads((Path(remit.__file__).parent / "web" / "words.json").read_text("utf-8"))
LAYOUT = (Path(__file__).parent / "layout.js").read_text("utf-8")
_CSP = (
    "addEventListener('securitypolicyviolation', (e) =>"
    " console.error(`CSP ${e.violatedDirective} ${e.blockedURI}`))"
)
# Gone on leaving, so that a value seen after Back is the one from coming back.
RESTORED = (
    "addEventListener('pageshow', (e) => { window.restored = e.persisted; });"
    " addEventListener('pagehide', () => { delete window.restored; });"
)


def engine(page):
    return page.context.browser.browser_type.name


def tab_key(page):
    """The key that walks links and buttons: Safari's engine on a Mac keeps Tab for fields."""
    return "Alt+Tab" if sys.platform == "darwin" and engine(page) == "webkit" else "Tab"


def wait_until(page, expression, seconds=8.0):
    """Poll from here: in Firefox the page's policy blocks the eval that wait_for_function loops."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            if page.evaluate(expression):
                return
        except Error as error:
            if "context was destroyed" not in str(error):  # else the page was navigating
                raise
        assert time.monotonic() < deadline, f"still not true after {seconds}s: {expression}"
        page.wait_for_timeout(50)


def came_back(page):
    """Whether Back restored this page from the back/forward cache; warns when it did not."""
    wait_until(page, "window.restored !== undefined")
    restored = page.evaluate("window.restored")
    if not restored:
        warnings.warn(
            f"{engine(page)}: Back loaded the page afresh, so no restore from the back/forward"
            " cache was tested",
            stacklevel=2,
        )
    return restored


def words(lang, key, **values):
    text = WORDS[lang][key]
    for name, value in values.items():
        text = text.replace(f"{{{name}}}", value)
    return text


class Stage:
    """One demo world, its server and the browsers that visit it."""

    def __init__(self, browser, folder):
        self.browser = browser
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.clock = Clock(datetime.now(IST))
        self.demo = build_demo(folder, origin=self.origin, clock=self.clock)
        self.pictures = os.environ.get("REMIT_PICTURES")
        if self.pictures:
            Path(self.pictures).mkdir(parents=True, exist_ok=True)
        self.errors = []  # console errors, page errors, CSP violations
        self.requests = []  # every address a page asked for
        self.layout = []
        self.held = {}  # everything each person's page has held, by person
        self._contexts = []
        self.serve()

    def serve(self):
        config = uvicorn.Config(
            self.demo.app,
            host="127.0.0.1",
            port=self.port,
            log_config=None,
            access_log=False,
            timeout_graceful_shutdown=0.2,
        )
        self.server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self.server.run, daemon=True)
        self._thread.start()
        wait_for(lambda: self.server.started, "the server")

    def stop_server(self):
        self.server.should_exit = True
        self._thread.join(timeout=10)
        assert not self._thread.is_alive(), "the server did not stop"

    def close(self):
        for context in self._contexts:
            context.close()
        self.stop_server()

    def page(self, **options):
        """A new browser context with one page, watched for errors and outside requests."""
        if self.browser.browser_type.name == "firefox":
            options.pop("is_mobile", None)  # Firefox has no such option: size and touch remain
        context = self.browser.new_context(device_scale_factor=2 if self.pictures else 1, **options)
        context.set_default_timeout(8000)
        context.add_init_script(_CSP)
        context.on("request", lambda request: self.requests.append(request.url))
        context.on(
            "console",
            lambda message: (
                message.type == "error"
                and self.errors.append(f"{message.text} at {message.location['url']}")
            ),
        )
        context.on("weberror", lambda error: self.errors.append(f"page error: {error.error}"))
        self._contexts.append(context)
        return context.new_page()

    def invite(self, person):
        return self.demo.links[person].split("#", 1)[1]

    def open_invite(self, page, person, lang="en"):
        """The person's link, opened and switched to `lang`, up to the code box."""
        with page.expect_response(lambda r: r.url.endswith("/api/join")):
            page.goto(self.demo.links[person])
        page.get_by_role("button", name=NAMES[lang], exact=True).click()
        expect(page.locator("html")).to_have_attribute("lang", lang)

    def code(self, page):
        """The newest one-time code, read from the demo's inbox page."""
        inbox = page.context.new_page()
        inbox.goto(f"{self.origin}/demo/inbox")
        code = inbox.locator(".row strong").first.inner_text()
        inbox.close()
        return code

    def join(self, person, lang="en", page=None):
        """A signed-in page showing the open bill, on a new phone unless `page` is given."""
        page = page or self.page(**PHONE)
        self.open_invite(page, person, lang)
        page.locator("#code").fill(self.code(page))
        page.locator('[data-focus="confirm"]').click()
        page.locator('[data-focus="open"]').click()
        expect(page.locator(".shell")).to_be_visible()
        return page

    def offer(self):
        return self.demo.services.agreements.current(SELLER_101)

    def step_until(self, done, most=30):
        """Step until `done`, which must ask the server, not the screen; let presses land first."""
        for _ in range(most):
            if done():
                return
            self.demo.step()
        assert done(), f"not reached in {most} steps"

    def remember(self, page, who):
        """Keep everything the page holds now: markup, attributes and typed values."""
        self.held.setdefault(who, []).append(held(page))

    def look(self, page, screen, who, lang, view=None, page_lang=None):
        """Check this screen at every size, keep a picture of each and what it holds."""
        before = page.viewport_size
        for width, height in SIZES:
            page.set_viewport_size({"width": width, "height": height})
            if view and width < 900:
                page.locator(f'[data-focus="tab-{view}"]').click()
            page.evaluate("document.fonts.ready.then(() => true)")
            where = f"{lang} {width}px {screen} ({who})"
            self.layout += [f"{where}: {problem}" for problem in page.evaluate(LAYOUT, width)]
            shown = page.locator("html").get_attribute("lang")
            if shown != (page_lang or lang):
                self.layout.append(f"{where}: <html lang> is {shown}")
            if self.pictures:
                page.screenshot(path=f"{self.pictures}/{lang}-{width}-{screen}-{who}.png")
        page.set_viewport_size(before)
        if view and view != "room" and before["width"] < 900:
            page.locator('[data-focus="tab-room"]').click()
        self.remember(page, who)


class Hold:
    """Holds back every request of `page` for `pattern` until `release`."""

    def __init__(self, page, pattern):
        self._waiting = []
        self._open = False
        page.route(pattern, self._take)

    def _take(self, route):
        if self._open:
            route.continue_()
        else:
            self._waiting.append(route)

    def release(self):
        self._open = True
        while self._waiting:
            self._waiting.pop(0).continue_()


def held(page):
    return page.evaluate(
        "document.documentElement.outerHTML + '\\n' + "
        "[...document.querySelectorAll('input, textarea')].map((n) => n.value).join('\\n')"
    )
