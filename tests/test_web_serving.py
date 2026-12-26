"""How the web service serves the pages, and what those files load."""

import errno
import json
import os
import re
from urllib.parse import urljoin

import pytest
from conftest import assert_error
from fastapi.testclient import TestClient
from web_files import ASSETS, FONT_TYPES, WEB, Page, literals, read, static_files

OUTSIDE = re.compile(r"""(?:https?|wss?)://(?!www\.w3\.org/)|url\(\s*['"]?//|@import\s+['"]//""")


@pytest.mark.parametrize("path", ["/", "/join"])
def test_page_is_served(world, path):
    response = world.browser().get(path)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.content == (WEB / "index.html").read_bytes()


@pytest.mark.parametrize("name", ASSETS)
def test_asset_is_served_with_its_type(world, name):
    response = world.browser().get(f"/web/{name}")

    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] in ASSETS[name]
    assert response.content == (WEB / name).read_bytes()


def test_every_file_in_the_web_folder_is_served(world):
    client = world.browser()
    files = static_files()

    assert {path.name for path in files} >= set(ASSETS)
    for path in files:
        response = client.get(f"/web/{path.relative_to(WEB).as_posix()}")
        assert (response.status_code, response.content) == (200, path.read_bytes()), path.name
        if path.suffix in FONT_TYPES:
            assert response.headers["content-type"] == FONT_TYPES[path.suffix]


@pytest.mark.parametrize(
    "path",
    [
        "/web/%2e%2e/api.py",
        "/web/..%2fapi.py",
        "/web/%2e%2e%2fapi.py",
        "/web/..%5capi.py",
        "/web/fonts/%2e%2e/%2e%2e/api.py",
        "/web/%2e%2e",
        "/web/%2fetc%2fpasswd",
        "/web//etc/passwd",
        "/web/%00",
        "/web/" + "a" * 300,
        "/web/",
        "/web/fonts",
        "/web/nope.js",
        "/web/app.js/x",
        "/app.js",
    ],
)
def test_nothing_outside_the_web_files_is_found(world, path):
    client = TestClient(world.app(), raise_server_exceptions=False)

    assert_error(client.get(path, follow_redirects=False), 404, "not_found")


@pytest.mark.parametrize("code", [errno.EINVAL, errno.EACCES, errno.EIO])
def test_web_file_that_cannot_be_looked_up_is_not_found(world, monkeypatch, caplog, code):
    real = os.stat

    def stat(path, *args, **kwargs):
        if str(path).endswith("app.js"):
            raise OSError(code, "no such luck")  # EACCES makes a PermissionError
        return real(path, *args, **kwargs)

    client = TestClient(world.app(), raise_server_exceptions=False)
    monkeypatch.setattr(os, "stat", stat)

    assert_error(client.get("/web/app.js"), 404, "not_found")
    assert client.get("/web/app.css").status_code == 200
    assert "web file lookup failed" in caplog.text


def test_index_html_loads_only_its_own_files(world):
    page = Page()
    client = world.browser()
    tags = dict(page.tags)  # the last of each tag; enough for <html>
    viewport = [a["content"] for t, a in page.tags if t == "meta" and a.get("name") == "viewport"]
    loading = ("src", "href", "action", "srcset", "poster", "data", "formaction")
    refs = [value for name, value in page.attributes() if name in loading]

    assert tags["html"].get("lang")
    assert len(viewport) == 1
    assert "width=device-width" in viewport[0]
    assert not re.search(r"user-scalable\s*=\s*(no|0)|maximum-scale", viewport[0])
    assert {"/web/app.js", "/web/app.css"} <= set(refs)
    assert [r for r in refs if not (r.startswith(("/web/", "#", "data:image/")) or r == "/")] == []
    for ref in refs:
        if ref.startswith("/web/"):
            assert client.get(ref).status_code == 200, ref


def test_stylesheet_script_and_manifest_have_no_outside_address(world):
    client = world.browser()
    css = re.sub(r"/\*.*?\*/", "", read("app.css"), flags=re.DOTALL)
    written = literals(read("app.js"))
    icons = [icon["src"] for icon in json.loads(read("manifest.webmanifest")).get("icons", [])]

    assert OUTSIDE.findall(css) == []
    assert [s for s in written if s.startswith("//") or OUTSIDE.search(s)] == []
    named = re.findall(r"""url\(\s*['"]?([^'")]+)""", css)
    for ref in [*named, *icons]:
        if not ref.startswith(("data:", "#")):
            path = urljoin("/web/app.css", ref)
            assert path.startswith("/web/"), ref
            assert client.get(path).status_code == 200, ref


def test_fonts_come_with_their_licence():
    assert (WEB / "app.css").is_file()
    fonts = [path for path in static_files() if path.suffix in FONT_TYPES]
    if not fonts:
        pytest.skip("no font files are stored: the page uses system fonts")

    for font in fonts:
        licences = [p for p in font.parent.iterdir() if re.search(r"OFL|LICEN[CS]E", p.name, re.I)]
        texts = [path.read_text(encoding="utf-8").lower() for path in licences]
        assert any("open font license" in text for text in texts), font.name
