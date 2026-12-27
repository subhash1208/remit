"""The messages on a bill: one room for both sides, and a private channel for each side."""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

from remit.agreement import Member, Role, Side
from remit.errors import InvalidRequestError, read_clock, require_text
from remit.store import append_only, transaction

_MAX_TEXT = 2000
# Unicode categories: control, format and the three kinds of space.
_INVISIBLE = frozenset({"Cc", "Cf", "Zs", "Zl", "Zp"})

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        bill_id TEXT NOT NULL, at TEXT NOT NULL, channel TEXT NOT NULL,
        side TEXT NOT NULL, role TEXT NOT NULL, author_id TEXT NOT NULL, text TEXT NOT NULL
    ) STRICT""",
    "CREATE INDEX IF NOT EXISTS messages_bill ON messages (bill_id)",
    *append_only("messages"),
)

# The one rule for what a side may see on a bill.
_VISIBLE = "bill_id = ? AND (channel = 'room' OR side = ?)"


class Channel(StrEnum):
    """ROOM is read by both sides, PRIVATE only by the side that wrote it."""

    ROOM = "room"
    PRIVATE = "private"


@dataclass(frozen=True)
class Message:
    """One message as posted."""

    id: int
    bill_id: str
    channel: Channel
    side: Side
    role: Role
    author_id: str
    text: str
    at: datetime


def clean_text(text: str) -> str:
    """The text as it would be saved, or InvalidRequestError if it cannot be a message."""
    require_text(text, "text")
    text = text.strip()
    if len(text) > _MAX_TEXT:
        raise InvalidRequestError(f"text must be at most {_MAX_TEXT} characters")
    try:
        text.encode()
    except UnicodeEncodeError:
        # `from None`: the chained error would carry the message text.
        raise InvalidRequestError("text must be valid Unicode") from None
    # Not Cn: an emoji newer than Python's Unicode table is unassigned here but visible.
    if all(unicodedata.category(char) in _INVISIBLE for char in text):
        raise InvalidRequestError("text must not be blank")
    return text


class Rooms:
    """Chat on bills, saved in the SQLite file at `path`."""

    def __init__(self, path: Path, *, clock: Callable[[], datetime]) -> None:
        self._path = path
        self._clock = clock
        with transaction(path) as db:
            for statement in _SCHEMA:
                db.execute(statement)

    def post(self, member: Member, channel: Channel, text: str) -> Message:
        """Save a message, trimmed at the ends."""
        if not isinstance(channel, Channel):
            raise InvalidRequestError("channel must be a Channel member")
        text = clean_text(text)
        now = read_clock(self._clock)
        with transaction(self._path) as db:
            cursor = db.execute(
                "INSERT INTO messages (bill_id, at, channel, side, role, author_id, text)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    member.bill_id,
                    now.isoformat(),
                    channel,
                    member.side,
                    member.role,
                    member.id,
                    text,
                ),
            )
        return Message(
            cast(int, cursor.lastrowid),  # always set after an INSERT
            member.bill_id,
            channel,
            member.side,
            member.role,
            member.id,
            text,
            now,
        )

    def messages(self, member: Member, channel: Channel) -> tuple[Message, ...]:
        """The channel's messages the member's side may see, oldest first."""
        with transaction(self._path, "BEGIN") as db:
            rows = db.execute(
                f"SELECT * FROM messages WHERE {_VISIBLE} AND channel = ? ORDER BY id",  # noqa: S608 - constant SQL
                (member.bill_id, member.side, channel),
            ).fetchall()
        return tuple(_message(row) for row in rows)

    def visible_seq(self, member: Member) -> int:
        """The newest message id this side may see, or 0."""
        with transaction(self._path, "BEGIN") as db:
            row = db.execute(
                f"SELECT COALESCE(MAX(id), 0) FROM messages WHERE {_VISIBLE}",  # noqa: S608 - constant SQL
                (member.bill_id, member.side),
            ).fetchone()
        return int(row[0])


def _message(row: sqlite3.Row) -> Message:
    return Message(
        id=row["id"],
        bill_id=row["bill_id"],
        channel=Channel(row["channel"]),
        side=Side(row["side"]),
        role=Role(row["role"]),
        author_id=row["author_id"],
        text=row["text"],
        at=datetime.fromisoformat(row["at"]),
    )
