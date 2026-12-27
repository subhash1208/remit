"""Readers for the files under src/remit/web, shared by the web page tests."""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import remit

ROOT = Path(__file__).parents[1]
WEB = Path(remit.__file__).parent / "web"
ASSETS = {
    "app.css": {"text/css"},
    "app.js": {"text/javascript", "application/javascript"},
    "words.json": {"application/json"},
    "manifest.webmanifest": {"application/manifest+json", "application/json"},
    "icon.svg": {"image/svg+xml"},
}
FONT_TYPES = {f".{kind}": f"font/{kind}" for kind in ("woff2", "woff", "ttf", "otf")}
KEY = re.compile(r"w_[a-z0-9_]+")
QUOTED_KEY = re.compile(r"""(['"`])(w_[a-z0-9_]+)\1""")
# Comments match too, without a group, so quotes inside them are not read as strings.
JS_TOKENS = re.compile(
    r"""//[^\n]*|/\*.*?\*/|'((?:\\.|[^'\\\n])*)'|"((?:\\.|[^"\\\n])*)"|`((?:\\.|[^`\\])*)`""",
    re.DOTALL,
)


class Page(HTMLParser):
    """The tags, attributes, shown words and script bodies of index.html."""

    def __init__(self):
        super().__init__()
        self.tags, self.texts, self.script_bodies = [], [], []
        self._inside = None
        self.feed(read("index.html"))

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, {name: value or "" for name, value in attrs}))
        self._inside = tag
        shown = ("aria-label", "placeholder", "title", "alt")
        self.texts += [value for name, value in attrs if name in shown and value]

    def handle_endtag(self, tag):
        self._inside = None

    def handle_data(self, data):
        if data.strip():
            found = self.script_bodies if self._inside in ("script", "style") else self.texts
            found.append(data.strip())

    def attributes(self):
        return [pair for _, attrs in self.tags for pair in attrs.items()]


def read(name):
    return (WEB / name).read_text(encoding="utf-8")


def static_files():
    return [path for path in WEB.rglob("*") if path.is_file()]


def words():
    def no_repeats(pairs):
        assert len(dict(pairs)) == len(pairs), "a key is written twice"
        return dict(pairs)

    return json.loads(read("words.json"), object_pairs_hook=no_repeats)


def literals(source):
    """Every string literal in JavaScript source, comments left out."""
    return [
        next(group for group in match.groups() if group is not None)
        for match in JS_TOKENS.finditer(source)
        if match.lastindex
    ]


def without_comments(source):
    return JS_TOKENS.sub(lambda match: match[0] if match.lastindex else " ", source)


def used_keys():
    """Word keys quoted whole in app.js or given as an attribute value in index.html."""
    in_script = {match[2] for match in QUOTED_KEY.finditer(without_comments(read("app.js")))}
    return in_script | {value for _, value in Page().attributes() if KEY.fullmatch(value)}
