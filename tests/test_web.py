"""The page tests the plan names: words, forbidden markup, security headers and the package."""

import re
import shutil
import subprocess
import zipfile
from collections import Counter

import pytest
from conftest import BILL, say
from fastapi.testclient import TestClient
from web_files import (
    ASSETS,
    KEY,
    QUOTED_KEY,
    ROOT,
    Page,
    literals,
    read,
    static_files,
    used_keys,
    without_comments,
    words,
)

TEXT_FILES = {".js", ".html", ".css", ".svg", ".json", ".webmanifest"}
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self';"
    " frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
SECURITY = {
    "content-security-policy": CSP,
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
}
LANGUAGE_NAMES = {"English", "हिन्दी", "తెలుగు"}


# Words


def test_every_language_has_the_same_words():
    every = words()

    assert set(every) == {"en", "hi", "te"}
    assert every["en"]
    assert set(every["hi"]) == set(every["en"]) == set(every["te"])
    assert [key for key in every["en"] if not KEY.fullmatch(key)] == []


def test_no_word_is_empty():
    for language, said in words().items():
        empty = [k for k, word in said.items() if not (isinstance(word, str) and word.strip())]
        assert empty == [], language


def test_amounts_and_placeholders_match_across_languages():
    every = words()

    def figures(word):
        return Counter(re.findall(r"\{\w+\}|\d[\d,]*", word))

    # Names, amounts and dates on screen come from the server, never from the mock-up.
    demo = re.compile(
        r"48,000|30,000|15,000|3,000|\b101\b|Kiran|Anand|Meera|किरण|కిరణ్"
        r"|December|दिसंबर|డిసెంబర్"
    )
    for key, english in every["en"].items():
        for language in ("en", "hi", "te"):
            word = every[language][key]
            assert figures(word) == figures(english), (language, key)
            assert not re.search(r"[{}]", re.sub(r"\{\w+\}", "", word)), (language, key)
            assert not demo.search(word), (language, key)


@pytest.mark.parametrize(("language", "script"), [("hi", r"[ऀ-ॿ]"), ("te", r"[ఀ-౿]")])
def test_words_are_in_the_languages_own_script(language, script):
    every = words()

    def needs_translating(word):
        bare = re.sub(r"\{\w+\}|Remit|Razorpay|UPI", "", word)
        return word not in LANGUAGE_NAMES and re.search(r"[A-Za-z]{2,}", bare)

    untranslated = [
        key
        for key, english in every["en"].items()
        if needs_translating(english) and not re.search(script, every[language][key])
    ]
    assert untranslated == []


def test_every_word_key_used_in_app_js_exists():
    unquoted = QUOTED_KEY.sub("", without_comments(read("app.js")))
    used = used_keys()

    assert re.findall(r"\bw_\w*", unquoted) == [], "quote each key whole; never build one"
    assert used
    assert used - set(words()["en"]) == set()


def test_every_word_is_used_by_the_page():
    assert set(words()["en"]) - used_keys() == set()


def test_no_english_sentence_is_written_in_app_js_or_index_html():
    # A capital and two more words, so a list of class names is not a sentence.
    sentence = re.compile(r"\b[A-Z][a-z']*[,.]? [A-Za-z']+[,.]? [A-Za-z']+")
    english = {w for w in words()["en"].values() if w[:1].isupper() and len(w) > 2}
    english -= LANGUAGE_NAMES | {"Remit", "Razorpay"}

    written = literals(read("app.js"))
    shown = Page().texts

    assert [s for s in written if sentence.search(s) or s in english] == []
    allowed = {"Remit", "English"}
    assert [s for s in shown if re.search(r"[A-Za-z]{2,}", s) and s not in allowed] == []


# Forbidden markup


def test_no_inner_html_or_inline_script():
    page = Page()
    scripts = [attrs for tag, attrs in page.tags if tag == "script"]

    assert scripts
    assert all(attrs.get("src") for attrs in scripts)
    assert page.script_bodies == []
    assert [tag for tag, _ in page.tags if tag == "style"] == []
    assert [name for name, _ in page.attributes() if name == "style" or name[:2] == "on"] == []
    forbidden = re.compile(
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\s*\(|new Function"
        r"""|setAttribute\(\s*['"]style"""
    )
    for path in static_files():
        if path.suffix in TEXT_FILES:
            assert forbidden.findall(path.read_text(encoding="utf-8")) == [], path.name


# Headers


def assert_headers(response, status, *, under_api=False):
    assert response.status_code == status
    for name, value in SECURITY.items():
        assert response.headers.get_list(name) == [value], name
    # The API is never stored; pages and files are asked for again each time.
    assert response.headers.get_list("cache-control") == ["no-store" if under_api else "no-cache"]


def test_page_sends_the_security_headers(world):
    client = world.browser()

    for path in ("/", "/join"):
        assert_headers(client.get(path), 200)


def test_assets_and_errors_outside_the_api_send_the_security_headers(world):
    client = world.browser()

    for name in ASSETS:
        assert_headers(client.get(f"/web/{name}"), 200)
    assert_headers(client.get("/web/nope.js"), 404)
    assert_headers(client.get("/nope"), 404)
    assert_headers(client.post("/"), 405)
    assert_headers(client.post("/", headers={"origin": "https://evil.example"}), 403)


def test_api_responses_and_errors_send_the_security_headers(world, monkeypatch):
    app = world.app(stream_seconds=0.1)
    seller = world.sign_in("kiran", app)
    bill = f"/api/bills/{BILL}"
    evil = {"origin": "https://evil.example"}
    answers = [
        (seller.get("/api/me"), 200),
        (say(seller, "hi"), 201),
        (seller.get(f"{bill}/stream"), 200),
        (world.browser(app).get("/api/me"), 401),
        (seller.post("/api/leave", headers=evil), 403),
        (seller.get("/api/nope"), 404),
        (seller.delete("/api/me"), 405),
        (seller.post("/api/leave", content=b"x" * 65_537), 413),
        (say(seller, " "), 422),
    ]
    for response, status in answers:
        assert_headers(response, status, under_api=True)

    def crash(member):
        raise RuntimeError

    monkeypatch.setattr(world.services.agreements, "current", crash)
    crashing = TestClient(app, raise_server_exceptions=False)
    crashing.cookies.set("remit_session", seller.cookies["remit_session"])
    assert_headers(crashing.get(bill), 500, under_api=True)


# The package


def test_web_files_are_in_the_built_package(tmp_path):
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not on PATH")
    command = [uv, "build", "--wheel", "--offline", "--out-dir", str(tmp_path)]
    built = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120)
    if built.returncode and "offline" in built.stderr.lower():
        pytest.skip(f"the build backend cannot run offline: {built.stderr.strip()}")
    assert built.returncode == 0, built.stderr

    (wheel,) = tmp_path.glob("*.whl")
    with zipfile.ZipFile(wheel) as package:
        packed = set(package.namelist())

    wanted = {f"remit/web/{name}" for name in ("index.html", *ASSETS)}
    wanted |= {path.relative_to(ROOT / "src").as_posix() for path in static_files()}
    assert wanted - packed == set()
