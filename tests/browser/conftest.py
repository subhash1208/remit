"""One Chromium for the browser tests and a fresh demo world for each test that wants one."""

import os
from pathlib import Path

import pytest
from playwright.sync_api import Error, sync_playwright

from browser.stage import Stage
from remit import api

_PREINSTALLED = Path("/opt/pw-browsers/chromium")


# Package scope: Playwright's sync API keeps an event loop, which must end with these tests.
@pytest.fixture(scope="package")
def chromium():
    path = os.environ.get("REMIT_CHROMIUM") or (
        str(_PREINSTALLED) if _PREINSTALLED.exists() else None
    )
    with sync_playwright() as playwright:
        try:
            # Playwright turns the back/forward cache off; phones have it, so Back must too.
            browser = playwright.chromium.launch(
                executable_path=path, ignore_default_args=["--disable-back-forward-cache"]
            )
        except Error as exc:
            if path is None and "Executable doesn't exist" in str(exc):
                pytest.skip("no Chromium: set REMIT_CHROMIUM or install Playwright's browser")
            raise
        yield browser
        browser.close()


@pytest.fixture(scope="package", autouse=True)
def quick_stream():
    """The live stream looks ten times a second, so tests do not sit through its one second."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(api, "_STREAM_TICK_SECONDS", 0.1)
        yield


@pytest.fixture
def stage(chromium, tmp_path):
    world = Stage(chromium, tmp_path)
    yield world
    world.close()
