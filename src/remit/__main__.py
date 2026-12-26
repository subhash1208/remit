"""Run the demo: `uv run python -m remit`."""

import os
import signal
import sys
import tempfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

import uvicorn

from remit.demo import build_demo, settings_from

# Open live-update streams would otherwise hold up a stop for minutes.
_SHUTDOWN_SECONDS = 3


def main() -> None:
    """Serve the demo from a temporary folder until Ctrl+C or SIGTERM."""
    try:
        settings = settings_from(os.environ)
    except ValueError as exc:
        sys.exit(str(exc))
    # uvicorn raises the signal again once it has shut down: as an interrupt rather than a
    # kill, the folder is still removed.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    with suppress(KeyboardInterrupt), tempfile.TemporaryDirectory(prefix="remit-demo-") as folder:
        demo = build_demo(Path(folder), origin=settings.origin, clock=lambda: datetime.now(UTC))
        for person, link in demo.links.items():
            print(f"{person.title()}: {link}", flush=True)
        print(f"One-time codes: {settings.origin}/demo/inbox", flush=True)
        demo.start()
        try:
            uvicorn.run(
                demo.app,
                host=settings.host,
                port=settings.port,
                access_log=False,
                timeout_graceful_shutdown=_SHUTDOWN_SECONDS,
            )
        finally:
            demo.stop()


if __name__ == "__main__":
    main()
