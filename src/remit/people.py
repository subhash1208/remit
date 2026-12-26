"""Who a person is and which bills are theirs, joined by an invite link and a one-time code."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

from remit.agreement import Member, Role, Side
from remit.errors import InvalidRequestError, read_clock, require_text
from remit.store import transaction

_INVITE_LIFETIME = timedelta(days=30)
SESSION_LIFETIME = timedelta(days=7)
_CODE_LIFETIME = timedelta(minutes=10)
_CODE_WINDOW = timedelta(hours=1)
_CODES_PER_WINDOW = 5
_WRONG_TRIES = 5
# A payment link reference is "<bill id>-<seq>" and may have at most 40 characters.
_MAX_BILL_ID = 36
_JOIN_FAILED = "This link or code did not work. Ask for a new one."

_log = logging.getLogger(__name__)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS people (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, company TEXT NOT NULL, language TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS bills (
        bill_id TEXT PRIMARY KEY, seller TEXT NOT NULL, buyer TEXT NOT NULL, reason TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS invites (
        hash TEXT PRIMARY KEY, person_id TEXT NOT NULL, expires_at TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS codes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, invite_hash TEXT NOT NULL, hash TEXT NOT NULL,
        created_at TEXT NOT NULL, wrong_tries INTEGER NOT NULL DEFAULT 0,
        used INTEGER NOT NULL DEFAULT 0
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS sessions (
        hash TEXT PRIMARY KEY, person_id TEXT NOT NULL, expires_at TEXT NOT NULL
    ) STRICT""",
)


class Language(StrEnum):
    """What a person reads."""

    EN = "en"
    HI = "hi"
    TE = "te"


@dataclass(frozen=True)
class Person:
    """Someone who works for one company."""

    id: str
    name: str
    company: str
    language: Language


@dataclass(frozen=True)
class BillSides:
    """The two companies on a bill."""

    bill_id: str
    seller: str
    buyer: str
    reason: str = ""  # a word key for why the bill is stuck


class JoinError(Exception):
    """A link or code was refused; the message is the same for every cause."""

    def __init__(self) -> None:
        super().__init__(_JOIN_FAILED)


class People:
    """People, their bills and their sign-ins, saved in the SQLite file at `path`."""

    def __init__(
        self,
        path: Path,
        *,
        clock: Callable[[], datetime],
        send_code: Callable[[Person, str], None],
    ) -> None:
        self._path = path
        self._clock = clock
        self._send_code = send_code
        with transaction(path) as db:
            for statement in _SCHEMA:
                db.execute(statement)

    def add_person(self, person: Person) -> None:
        """Add a person; the id must be new."""
        require_text(person.id, "person.id")
        require_text(person.name, "person.name")
        require_text(person.company, "person.company")
        try:
            with transaction(self._path) as db:
                db.execute(
                    "INSERT INTO people VALUES (?, ?, ?, ?)",
                    (person.id, person.name, person.company, person.language),
                )
        except sqlite3.IntegrityError:
            raise InvalidRequestError(f"person {person.id} already exists") from None

    def add_bill(self, sides: BillSides) -> None:
        """Add a bill between two different companies; the id must be new."""
        require_text(sides.bill_id, "bill_id")
        if len(sides.bill_id) > _MAX_BILL_ID:
            raise InvalidRequestError(f"bill_id must be at most {_MAX_BILL_ID} characters")
        require_text(sides.seller, "seller")
        require_text(sides.buyer, "buyer")
        if sides.seller == sides.buyer:
            raise InvalidRequestError("seller and buyer must be different companies")
        try:
            with transaction(self._path) as db:
                db.execute(
                    "INSERT INTO bills VALUES (?, ?, ?, ?)",
                    (sides.bill_id, sides.seller, sides.buyer, sides.reason),
                )
        except sqlite3.IntegrityError:
            raise InvalidRequestError(f"bill {sides.bill_id} already exists") from None

    def bill(self, bill_id: str) -> BillSides:
        """The companies on a known bill."""
        sides = self._find_bill(bill_id)
        if sides is None:
            raise InvalidRequestError(f"no bill {bill_id}")
        return sides

    def invite(self, person_id: str) -> str:
        """Make the secret for a person's link."""
        now = read_clock(self._clock)
        secret = secrets.token_urlsafe(32)
        with transaction(self._path) as db:
            if db.execute("SELECT 1 FROM people WHERE id = ?", (person_id,)).fetchone() is None:
                raise InvalidRequestError(f"no person {person_id}")
            db.execute(
                "INSERT INTO invites VALUES (?, ?, ?)",
                (_hash(secret), person_id, (now + _INVITE_LIFETIME).isoformat()),
            )
        return secret

    def request_code(self, invite: str) -> None:
        """Send a new code for a link, cancelling the one before."""
        now = read_clock(self._clock)
        code = f"{secrets.randbelow(1_000_000):06d}"
        invite_hash = _hash(invite)
        with transaction(self._path) as db:
            person = _invited(db, invite_hash, now)
            recent = sum(
                datetime.fromisoformat(row["created_at"]) > now - _CODE_WINDOW
                for row in db.execute(
                    "SELECT created_at FROM codes WHERE invite_hash = ?", (invite_hash,)
                )
            )
            if recent >= _CODES_PER_WINDOW:
                raise _refused("too many codes", person.id)
            db.execute(
                "INSERT INTO codes (invite_hash, hash, created_at) VALUES (?, ?, ?)",
                (invite_hash, _hash(code), now.isoformat()),
            )
        # Outside the transaction, so a slow sender never holds the database lock.
        self._send_code(person, code)

    def confirm(self, invite: str, code: str) -> str:
        """Trade a link and its live code for a session secret."""
        now = read_clock(self._clock)
        session = secrets.token_urlsafe(32)
        invite_hash = _hash(invite)
        with transaction(self._path) as db:
            person = _invited(db, invite_hash, now)
            # Only the newest code counts, which is what cancels the older ones.
            row = db.execute(
                "SELECT * FROM codes WHERE invite_hash = ? ORDER BY id DESC LIMIT 1",
                (invite_hash,),
            ).fetchone()
            if row is None:
                raise _refused("no code was asked for", person.id)
            if row["used"]:
                raise _refused("code already used", person.id)
            if row["wrong_tries"] >= _WRONG_TRIES:
                raise _refused("too many wrong tries", person.id)
            if now >= datetime.fromisoformat(row["created_at"]) + _CODE_LIFETIME:
                raise _refused("code expired", person.id)
            matched = hmac.compare_digest(row["hash"], _hash(code))
            if matched:
                db.execute("UPDATE codes SET used = 1 WHERE id = ?", (row["id"],))
                db.execute(
                    "INSERT INTO sessions VALUES (?, ?, ?)",
                    (_hash(session), person.id, (now + SESSION_LIFETIME).isoformat()),
                )
            else:
                db.execute(
                    "UPDATE codes SET wrong_tries = wrong_tries + 1 WHERE id = ?", (row["id"],)
                )
        # Raised after the commit, so a wrong try stays counted.
        if not matched:
            raise _refused("wrong code", person.id)
        return session

    def person(self, session: str) -> Person | None:
        """Who holds a live session, if anyone."""
        now = read_clock(self._clock)
        with transaction(self._path, "BEGIN") as db:
            row = db.execute(
                "SELECT people.*, expires_at FROM sessions JOIN people ON people.id = person_id"
                " WHERE hash = ?",
                (_hash(session),),
            ).fetchone()
        if row is None or now >= datetime.fromisoformat(row["expires_at"]):
            return None
        return _person(row)

    def end_session(self, session: str) -> None:
        """Sign a session out; an unknown one is ignored."""
        with transaction(self._path) as db:
            db.execute("DELETE FROM sessions WHERE hash = ?", (_hash(session),))

    def set_language(self, person_id: str, language: Language) -> None:
        """Change what a known person reads."""
        with transaction(self._path) as db:
            cursor = db.execute(
                "UPDATE people SET language = ? WHERE id = ?", (language, person_id)
            )
            if cursor.rowcount == 0:
                raise InvalidRequestError(f"no person {person_id}")

    def member(self, person: Person, bill_id: str) -> Member | None:
        """The person as an owner on the bill, or None if their company is not on it."""
        sides = self._find_bill(bill_id)
        return None if sides is None else member_on(person, sides)

    def bills(self, person: Person) -> tuple[BillSides, ...]:
        """The bills of the person's company, in bill id order."""
        return self.bills_of(person.company)

    def bills_of(self, company: str) -> tuple[BillSides, ...]:
        """A company's bills on either side, in bill id order."""
        with transaction(self._path, "BEGIN") as db:
            rows = db.execute(
                "SELECT * FROM bills WHERE seller = ? OR buyer = ? ORDER BY bill_id",
                (company, company),
            ).fetchall()
        return tuple(_sides(row) for row in rows)

    def names(self, bill_id: str) -> dict[str, str]:
        """The name of each person of the bill's two companies, by id."""
        sides = self.bill(bill_id)
        with transaction(self._path, "BEGIN") as db:
            rows = db.execute(
                "SELECT id, name FROM people WHERE company IN (?, ?)", (sides.seller, sides.buyer)
            ).fetchall()
        return {row["id"]: row["name"] for row in rows}

    def owner_language(self, company: str) -> Language:
        """What the company's first person reads."""
        with transaction(self._path, "BEGIN") as db:
            row = db.execute(
                "SELECT language FROM people WHERE company = ? ORDER BY rowid LIMIT 1", (company,)
            ).fetchone()
        if row is None:
            raise InvalidRequestError(f"no person at company {company}")
        return Language(row["language"])

    def languages(self, bill_id: str) -> frozenset[Language]:
        """Every language read by the people of the bill's two companies."""
        sides = self.bill(bill_id)
        with transaction(self._path, "BEGIN") as db:
            rows = db.execute(
                "SELECT DISTINCT language FROM people WHERE company IN (?, ?)",
                (sides.seller, sides.buyer),
            ).fetchall()
        return frozenset(Language(row["language"]) for row in rows)

    def _find_bill(self, bill_id: str) -> BillSides | None:
        with transaction(self._path, "BEGIN") as db:
            row = db.execute("SELECT * FROM bills WHERE bill_id = ?", (bill_id,)).fetchone()
        return None if row is None else _sides(row)


def member_on(person: Person, sides: BillSides) -> Member | None:
    """The person as an owner on these sides, or None if their company is neither."""
    # shortcut: companies are matched by name, give them ids before two companies
    # can share a name.
    if person.company not in (sides.seller, sides.buyer):
        return None
    side = Side.SELLER if person.company == sides.seller else Side.BUYER
    return Member(sides.bill_id, side, Role.OWNER, person.id)


def _refused(cause: str, person_id: str | None = None) -> JoinError:
    """Log why a link or code was refused; never pass a secret or a name here."""
    _log.warning("join refused: %s (person %s)", cause, person_id or "unknown")
    return JoinError()


def _hash(secret: str) -> str:
    # surrogatepass: a malformed string from a client is refused like any other, not a crash.
    return hashlib.sha256(secret.encode("utf-8", "surrogatepass")).hexdigest()


def _sides(row: sqlite3.Row) -> BillSides:
    return BillSides(row["bill_id"], row["seller"], row["buyer"], row["reason"])


def _person(row: sqlite3.Row) -> Person:
    return Person(row["id"], row["name"], row["company"], Language(row["language"]))


def _invited(db: sqlite3.Connection, invite_hash: str, now: datetime) -> Person:
    """Who a live link belongs to; raise JoinError for any other."""
    row = db.execute(
        "SELECT people.*, expires_at FROM invites JOIN people ON people.id = person_id"
        " WHERE hash = ?",
        (invite_hash,),
    ).fetchone()
    if row is None:
        raise _refused("unknown link")
    if now >= datetime.fromisoformat(row["expires_at"]):
        raise _refused("link expired", row["id"])
    return _person(row)
