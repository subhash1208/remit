"""The background step, the environment settings and `python -m remit` as a real process."""

import logging
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
from demo_stage import BILL, bill_ids, new_demo, room, wait_for

from remit.demo import settings_from

LEAK = "SECRET-MARK Kiran Traders 123456 http://testserver/join#abc"
POSIX_SIGNALS = pytest.mark.skipif(
    sys.platform == "win32",
    reason="needs POSIX signals: on Windows SIGTERM kills the server and SIGINT cannot be sent",
)


@pytest.fixture
def demo(tmp_path, clock):
    return new_demo(tmp_path / "demo", clock)


def watch_advance(demo, monkeypatch, bad=None):
    """Record every bill the step advances; raise for `bad`, or for all when it is "*"."""
    real = demo.services.settlement.advance
    seen = []

    def advance(bill_id, customer_name):
        seen.append(bill_id)
        if bad in (bill_id, "*"):
            raise RuntimeError(LEAK)
        real(bill_id, customer_name)

    monkeypatch.setattr(demo.services.settlement, "advance", advance)
    return seen


@pytest.mark.parametrize("position", range(4))
def test_step_error_in_one_bill_does_not_stop_the_others(demo, monkeypatch, caplog, position):
    ids = bill_ids(demo)
    bad = ids[position]
    seen = watch_advance(demo, monkeypatch, bad)

    demo.step()

    assert sorted(seen) == sorted(ids)
    assert any(
        record.name == "remit.demo"
        and record.levelno >= logging.WARNING
        and bad in record.getMessage()
        for record in caplog.records
    )
    for part in ("SECRET-MARK", "Kiran", "123456", "join#"):
        assert part not in caplog.text


def test_step_error_in_an_agents_turn_does_not_stop_the_others(demo, monkeypatch, caplog):
    real = demo.seller_erp.get_invoice

    def get_invoice(bill_id):
        if bill_id == BILL:
            raise RuntimeError(LEAK)
        return real(bill_id)

    monkeypatch.setattr(demo.seller_erp, "get_invoice", get_invoice)
    seen = watch_advance(demo, monkeypatch)

    demo.step()

    assert sorted(seen) == sorted(bill_ids(demo))
    assert "SECRET-MARK" not in caplog.text


def test_start_runs_the_step_until_stopped(tmp_path, clock):
    demo = new_demo(tmp_path / "demo", clock, tick_seconds=0.01)
    demo.start()
    try:
        wait_for(lambda: room(demo), "the first message")
    finally:
        demo.stop()


def test_start_keeps_running_after_a_bill_fails(tmp_path, clock, monkeypatch):
    demo = new_demo(tmp_path / "demo", clock, tick_seconds=0.01)
    seen = watch_advance(demo, monkeypatch, "*")
    demo.start()
    try:
        wait_for(lambda: len(seen) >= 12, "a third pass")
    finally:
        demo.stop()


def test_stop_ends_the_thread_within_two_seconds(demo, monkeypatch):
    seen = watch_advance(demo, monkeypatch)
    before = set(threading.enumerate())
    demo.start()
    wait_for(lambda: seen, "the first pass")

    started = time.monotonic()
    demo.stop()

    assert time.monotonic() - started < 2
    assert not [thread for thread in set(threading.enumerate()) - before if thread.is_alive()]


def test_settings_from_empty_environment_gives_the_defaults():
    settings = settings_from({})

    assert (settings.host, settings.port, settings.origin) == (
        "127.0.0.1",
        8000,
        "http://127.0.0.1:8000",
    )


def test_settings_from_environment_values_are_used():
    env = {"REMIT_HOST": "0.0.0.0", "PORT": "9123", "REMIT_ORIGIN": "https://demo.example.test"}

    settings = settings_from(env)

    assert (settings.host, settings.port, settings.origin) == (
        "0.0.0.0",
        9123,
        "https://demo.example.test",
    )


@pytest.mark.parametrize(
    ("env", "origin"),
    [
        ({"PORT": "80"}, "http://127.0.0.1"),
        ({"PORT": "80", "REMIT_HOST": "::1"}, "http://[::1]"),
        ({"PORT": "8080", "REMIT_HOST": "::1"}, "http://[::1]:8080"),
        ({"PORT": "80", "REMIT_ORIGIN": "https://a.example.test/"}, "https://a.example.test"),
    ],
    ids=["port 80", "IPv6 on port 80", "IPv6 on another port", "given origin with a slash"],
)
def test_settings_from_origin_is_written_as_a_browser_sends_it(env, origin):
    assert settings_from(env).origin == origin


@pytest.mark.parametrize("port", ["abc", "80.5", "-1", "70000"])
def test_settings_from_bad_port_names_the_variable(port):
    with pytest.raises(ValueError, match="PORT"):
        settings_from({"PORT": port})


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def environment(temp, **extra):
    temp.mkdir(exist_ok=True)
    return {**os.environ, "PYTHONUNBUFFERED": "1", "TMPDIR": str(temp), **extra}


@contextmanager
def server(tmp_path, name="run"):
    """`python -m remit` on a free local port, ready to answer; killed if a test leaves it."""
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    env = environment(
        tmp_path / "temp", REMIT_HOST="127.0.0.1", PORT=str(port), REMIT_ORIGIN=origin
    )
    log = tmp_path / f"{name}.log"
    with log.open("w") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "remit"],
            env=env,
            cwd=tmp_path,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    client = httpx.Client(base_url=origin, headers={"origin": origin}, trust_env=False)

    def ready():
        assert process.poll() is None, f"the server stopped:\n{log.read_text()}"
        try:
            return client.get("/").status_code == 200
        except httpx.TransportError:
            return False

    try:
        wait_for(ready, "the server", seconds=20)
        links = {}
        for person in ("Kiran", "Meera"):
            found = re.search(rf"{person}.*{re.escape(origin)}/join#([\w-]+)", log.read_text())
            assert found, f"no link for {person}:\n{log.read_text()}"
            links[person] = found[1]
        yield SimpleNamespace(process=process, client=client, links=links, log=log)
    finally:
        client.close()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


@POSIX_SIGNALS
@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_main_serves_and_stops_with_a_stream_open(tmp_path, stop):
    with server(tmp_path) as running:
        client, invite = running.client, running.links["Kiran"]
        assert len(list((tmp_path / "temp").iterdir())) == 1
        assert client.post("/api/join", json={"invite": invite}).status_code == 204
        code = re.search(r"(?<![\w#])\d{6}(?!\w)", client.get("/demo/inbox").text)[0]
        body = {"invite": invite, "code": code}
        assert client.post("/api/join/confirm", json=body).status_code == 204
        wait_for(lambda: client.get(f"/api/bills/{BILL}").json()["room"], "the background step")

        with client.stream("GET", f"/api/bills/{BILL}/stream") as stream:
            assert stream.status_code == 200
            lines = stream.iter_lines()  # kept: dropping the iterator would close the stream
            assert next(lines) == ": open"  # arrives well inside the client's 5 s timeout
            running.process.send_signal(stop)
            returned = running.process.wait(timeout=8)

        assert returned in (0, -stop, 128 + stop), running.log.read_text()
        assert code not in running.log.read_text()
    assert list((tmp_path / "temp").iterdir()) == []


@POSIX_SIGNALS
def test_main_each_start_uses_its_own_temporary_folder(tmp_path):
    with server(tmp_path, "one") as one, server(tmp_path, "two") as two:
        assert len(list((tmp_path / "temp").iterdir())) == 2
        assert one.links != two.links
        for running in (one, two):
            running.process.send_signal(signal.SIGTERM)
            running.process.wait(timeout=8)

    assert list((tmp_path / "temp").iterdir()) == []


@pytest.mark.parametrize(
    ("extra", "named"),
    [({"PORT": "abc"}, "PORT"), ({"REMIT_HOST": "203.0.113.1"}, "203.0.113.1")],
    ids=["bad port", "address this machine does not have"],
)
def test_main_that_cannot_start_says_why_and_leaves_nothing(tmp_path, extra, named):
    env = environment(tmp_path / "temp", **{"PORT": str(free_port()), **extra})

    result = subprocess.run(
        [sys.executable, "-m", "remit"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=20,
    )

    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert named in output or "error while attempting to bind" in output.lower()
    assert "PORT" not in extra or "Traceback" not in output
    assert list((tmp_path / "temp").iterdir()) == []
