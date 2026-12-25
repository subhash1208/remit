"""What a refused link or code leaves in the log: a cause, and no secret or name."""

import hashlib
import logging
import secrets
from datetime import timedelta

import pytest
from conftest import SELLER_CO

from remit.people import JoinError

MESSAGE = "This link or code did not work. Ask for a new one."


def test_each_refusal_logs_one_cause_and_no_secret_or_name(world, clock, monkeypatch, caplog):
    monkeypatch.setattr(secrets, "randbelow", lambda _: 918273)
    people = world.services.people
    links, sessions = [], []
    caplog.set_level(logging.DEBUG)

    def link():
        links.append(people.invite("kiran"))
        return links[-1]

    def with_code():
        invite = link()
        people.request_code(invite)
        return invite

    def refused(cause, person, call, *args):
        before = len(caplog.records)
        with pytest.raises(JoinError) as caught:
            call(*args)
        assert str(caught.value) == MESSAGE
        (record,) = caplog.records[before:]
        assert record.levelno == logging.WARNING
        assert record.getMessage() == f"join refused: {cause} (person {person})"

    links.append("made-up-link")
    refused("unknown link", "unknown", people.request_code, "made-up-link")
    refused("unknown link", "unknown", people.confirm, "made-up-link", "918273")
    refused("no code was asked for", "kiran", people.confirm, link(), "918273")
    refused("wrong code", "kiran", people.confirm, with_code(), "000000")

    used = with_code()
    sessions.append(people.confirm(used, "918273"))
    refused("code already used", "kiran", people.confirm, used, "918273")

    locked = with_code()
    for _ in range(5):
        refused("wrong code", "kiran", people.confirm, locked, "000000")
    refused("too many wrong tries", "kiran", people.confirm, locked, "918273")

    often = link()
    for _ in range(5):
        people.request_code(often)
    refused("too many codes", "kiran", people.request_code, often)

    old = with_code()
    clock.now += timedelta(minutes=10)
    refused("code expired", "kiran", people.confirm, old, "918273")
    clock.now += timedelta(days=30)
    refused("link expired", "kiran", people.request_code, old)
    refused("link expired", "kiran", people.confirm, old, "918273")

    secret_values = [*links, *sessions, "918273", "000000"]
    hashes = [hashlib.sha256(value.encode()).hexdigest() for value in secret_values]
    for hidden in (*secret_values, *hashes, "Kiran Test", "Meera Test", SELLER_CO):
        assert hidden not in caplog.text
