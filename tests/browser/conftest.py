"""One browser for the browser tests and a fresh demo world for each test that wants one.

REMIT_BROWSER picks chromium (the default), firefox or webkit. Naming one makes a missing browser
fail; unnamed, a machine without Chromium skips these tests.
"""

import os
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from browser.stage import Stage
from remit import api

_PREINSTALLED = Path("/opt/pw-browsers/chromium")
_NAMED = os.environ.get("REMIT_BROWSER")
_BROWSER = _NAMED or "chromium"
if _BROWSER not in ("chromium", "firefox", "webkit"):
    raise pytest.UsageError(f"REMIT_BROWSER must be chromium, firefox or webkit, not {_BROWSER!r}")


# In the failure report, not the header: -q, as CI runs it, prints no header.
@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport():
    report = yield
    report.sections.append(("browser", f"ran in {_BROWSER}"))
    return report


def _launch(playwright):
    if _BROWSER != "chromium":
        return getattr(playwright, _BROWSER).launch()
    path = os.environ.get("REMIT_CHROMIUM") or (
        str(_PREINSTALLED) if _PREINSTALLED.exists() else None
    )
    if path is None:
        # Full Chromium: left to itself, Playwright launches the headless shell.
        path = playwright.chromium.executable_path
        if not _NAMED and not Path(path).exists():
            pytest.skip("no Chromium: set REMIT_CHROMIUM or install Playwright's browser")
    # Playwright turns the back/forward cache off; phones have it, so Back must too.
    return playwright.chromium.launch(
        executable_path=path, ignore_default_args=["--disable-back-forward-cache"]
    )


# Package scope: Playwright's sync API keeps an event loop, which must end with these tests.
@pytest.fixture(scope="package")
def browser():
    with sync_playwright() as playwright:
        launched = _launch(playwright)
        yield launched
        launched.close()


@pytest.fixture(scope="package", autouse=True)
def quick_stream():
    """The live stream looks ten times a second, so tests do not sit through its one second."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(api, "_STREAM_TICK_SECONDS", 0.1)
        yield


@pytest.fixture
def stage(browser, tmp_path):
    world = Stage(browser, tmp_path)
    yield world
    world.close()
