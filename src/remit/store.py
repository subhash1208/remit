"""The SQLite transaction and append-only rules shared by every table in the service."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def transaction(path: Path, begin: str = "BEGIN IMMEDIATE") -> Iterator[sqlite3.Connection]:
    """Open `path` for one transaction; pass "BEGIN" to only read."""
    # isolation_level=None stops sqlite3 opening its own transactions around our BEGIN.
    with closing(sqlite3.connect(path, timeout=10, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        # Without this, INSERT OR REPLACE removes a row without firing the delete trigger.
        db.execute("PRAGMA recursive_triggers = ON")
        db.execute(begin)
        yield db
        db.commit()  # skipped on an exception; close then rolls back


def append_only(table: str) -> tuple[str, str]:
    """SQL for the triggers that stop rows in `table` being edited or deleted."""
    return (
        f"""CREATE TRIGGER IF NOT EXISTS {table}_no_update BEFORE UPDATE ON {table}
        BEGIN SELECT RAISE(ABORT, 'the record cannot be edited'); END""",
        f"""CREATE TRIGGER IF NOT EXISTS {table}_no_delete BEFORE DELETE ON {table}
        BEGIN SELECT RAISE(ABORT, 'the record cannot be deleted'); END""",
    )
