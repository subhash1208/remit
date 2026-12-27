"""The web layer: turns a session cookie into a `Member` and calls the other modules."""

import asyncio
import logging
import mimetypes
import os
import sqlite3
import threading
import time
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.types import Message as ASGIMessage

from remit.agreement import (
    Agreements,
    AlreadyAgreedError,
    EventKind,
    Member,
    OfferClosedError,
    Side,
    StaleOfferError,
)
from remit.errors import InvalidRequestError, PermissionDeniedError, UpstreamError
from remit.money import Money
from remit.people import SESSION_LIFETIME, JoinError, Language, People, Person, member_on
from remit.rooms import Channel, Rooms
from remit.settlement import NotReadyError, Settlement
from remit.views import event_json, message_json, offer_json, settlement_json, standing_json

_COOKIE = "remit_session"
_WEB = Path(__file__).parent / "web"
_SECURITY_HEADERS = {
    "content-security-policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self';"
        " frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
}
_MAX_BODY = 64 * 1024
# Browsers hold whole numbers exactly only up to here.
_MAX_PAISE = 2**53 - 1
_MESSAGES_PER_WINDOW = 30
_MESSAGE_WINDOW_SECONDS = 60.0
_STREAM_TICK_SECONDS = 1.0
_ERRORS: tuple[tuple[type[Exception], int, str], ...] = (
    (JoinError, 400, "join_failed"),
    (InvalidRequestError, 422, "invalid"),
    (StaleOfferError, 409, "bill_changed"),
    (AlreadyAgreedError, 409, "already_agreed"),
    (NotReadyError, 409, "not_ready"),
    (PermissionDeniedError, 403, "not_allowed"),
    (UpstreamError, 503, "try_again"),
    (sqlite3.OperationalError, 503, "try_again"),
)

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Services:
    """The modules the web layer calls."""

    people: People
    rooms: Rooms
    agreements: Agreements
    settlement: Settlement


class _Body(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _Invite(_Body):
    invite: str


class _Confirm(_Body):
    invite: str
    code: str


# strict=False on the enums: strict mode would refuse the plain strings that JSON carries.
class _LanguageChoice(_Body):
    language: Annotated[Language, Field(strict=False)]


class _NewMessage(_Body):
    channel: Annotated[Channel, Field(strict=False)]
    text: str


class _Limit(_Body):
    paise: Annotated[int, Field(ge=0, le=_MAX_PAISE)]


class _ApiError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


class _WebFiles(StaticFiles):
    # Starlette makes only some lookup errors a 404; Windows raises others for a long name.
    def lookup_path(self, path: str) -> tuple[str, os.stat_result | None]:
        try:
            return super().lookup_path(path)
        except OSError as exc:
            _log.warning("web file lookup failed with %s", type(exc).__name__)
            return "", None


class _MessageLimit:
    # shortcut: held in this process and lost on restart; move it to the database
    # when the service runs more than one worker.
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._attempts: dict[str, deque[float]] = {}

    def allow(self, person_id: str) -> bool:
        """Count one attempt and say whether it is within the limit."""
        with self._lock:
            now = time.monotonic()
            cutoff = now - _MESSAGE_WINDOW_SECONDS
            for key in [key for key, times in self._attempts.items() if times[-1] <= cutoff]:
                del self._attempts[key]
            times = self._attempts.setdefault(person_id, deque(maxlen=_MESSAGES_PER_WINDOW))
            allowed = len(times) < _MESSAGES_PER_WINDOW or times[0] <= cutoff
            times.append(now)
            return allowed


class _Guard:
    # A middleware, so it runs before the body is read or the session looked up.
    def __init__(self, app: ASGIApp, origin: str) -> None:
        self._app = app
        self._origin = origin

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def send_with_headers(message: ASGIMessage) -> None:
            if message["type"] == "http.response.start":
                _set_headers(MutableHeaders(scope=message), scope["path"])
            await send(message)

        headers = Headers(scope=scope)
        length = headers.get("content-length", "")
        if (
            scope["method"] not in ("GET", "HEAD", "OPTIONS")
            and headers.get("origin") != self._origin
        ):
            await _error(403, "wrong_origin")(scope, receive, send_with_headers)
        # Refused here because the library's limit lets a route that reads no body act first.
        elif length.isdecimal() and int(length) > _MAX_BODY:
            await _error(413, "too_large")(scope, receive, send_with_headers)
        else:
            await self._app(scope, receive, send_with_headers)


def create_app(services: Services, *, origin: str, stream_seconds: float = 300) -> FastAPI:
    """Build the web service; writes are accepted only from `origin`."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    # Caps bodies sent without a length. Set on the router, before the routes, because the
    # app-wide limit answers outside every middleware, without our error body or headers.
    app.router.max_body_size = _MAX_BODY
    app.add_middleware(_Guard, origin=origin)
    _add_error_handlers(app)
    limit = _MessageLimit()
    secure = origin.startswith("https://")

    def current_person(request: Request) -> Person:
        session = request.cookies.get(_COOKIE)
        person = services.people.person(session) if session else None
        if person is None:
            raise _ApiError(401, "no_session")
        return person

    Me = Annotated[Person, Depends(current_person)]  # noqa: N806 - a type alias

    def current_member(bill_id: str, person: Me) -> Member:
        member = services.people.member(person, bill_id)
        if member is None:
            raise _ApiError(404, "not_found")
        return member

    Mine = Annotated[Member, Depends(current_member)]  # noqa: N806 - a type alias

    # Python 3.13 knows no font types and Windows may remap .js, which nosniff would then block.
    mimetypes.add_type("text/javascript", ".js")
    for kind in ("woff2", "woff", "ttf", "otf"):
        mimetypes.add_type(f"font/{kind}", f".{kind}")

    @app.get("/")
    @app.get("/join")
    def page() -> FileResponse:
        return FileResponse(_WEB / "index.html")

    # check_dir=False lets the service start where the page files are absent.
    app.mount("/web", _WebFiles(directory=_WEB, check_dir=False))

    @app.post("/api/join", status_code=204)
    def join(body: _Invite) -> None:
        services.people.request_code(body.invite)

    @app.post("/api/join/confirm", status_code=204)
    def confirm(body: _Confirm, response: Response) -> None:
        response.set_cookie(
            _COOKIE,
            services.people.confirm(body.invite, body.code),
            max_age=int(SESSION_LIFETIME.total_seconds()),
            path="/",
            secure=secure,
            httponly=True,
            samesite="strict",
        )

    @app.post("/api/leave", status_code=204)
    def leave(person: Me, request: Request, response: Response) -> None:
        services.people.end_session(request.cookies[_COOKIE])
        response.delete_cookie(_COOKIE, path="/", secure=secure, httponly=True, samesite="strict")

    @app.get("/api/me")
    def me(person: Me) -> dict[str, str]:
        return {"name": person.name, "company": person.company, "language": person.language}

    @app.put("/api/me/language", status_code=204)
    def set_language(body: _LanguageChoice, person: Me) -> None:
        services.people.set_language(person.id, body.language)

    @app.get("/api/bills")
    def bills(person: Me) -> list[dict[str, object]]:
        listed: list[dict[str, object]] = []
        for sides in services.people.bills(person):
            member = member_on(person, sides)
            if member is None:
                raise RuntimeError("bills() returned a bill of another company")
            view = services.settlement.view(member)
            offer = services.agreements.current(member)
            private = services.rooms.messages(member, Channel.PRIVATE)
            listed.append(
                {
                    "bill_id": sides.bill_id,
                    "other_company": sides.buyer if member.side is Side.SELLER else sides.seller,
                    **standing_json(member, view, offer, private),
                    "state": view.state,
                    "reason": sides.reason or None,
                }
            )
        return listed

    # shortcut: a snapshot returns the whole history, page it when bills gather
    # thousands of messages or events.
    @app.get("/api/bills/{bill_id}")
    def snapshot(person: Me, member: Mine) -> dict[str, object]:
        sides = services.people.bill(member.bill_id)
        view = services.settlement.view(member)
        offer = services.agreements.current(member)
        history = services.agreements.history(member)
        limits = [
            event.amount
            for event in history
            if event.kind is EventKind.LIMIT_SET and event.side is member.side
        ]
        room, private = (
            services.rooms.messages(member, channel) for channel in (Channel.ROOM, Channel.PRIVATE)
        )
        names = services.people.names(member.bill_id)
        return {
            "bill_id": member.bill_id,
            "my_side": member.side,
            "my_company": person.company,
            "other_company": sides.buyer if member.side is Side.SELLER else sides.seller,
            **standing_json(member, view, offer, private),
            "settlement": settlement_json(view),
            "limit_paise": limits[-1].paise if limits and limits[-1] is not None else None,
            "room": [message_json(message, names) for message in room],
            "private": [message_json(message, names) for message in private],
            "history": [event_json(event) for event in history],
        }

    def within_message_limit(member: Mine) -> Member:
        # A dependency, so an attempt with a bad body is counted too.
        if not limit.allow(member.id):
            raise _ApiError(429, "too_fast")
        return member

    @app.post("/api/bills/{bill_id}/messages", status_code=201)
    def post_message(
        body: _NewMessage, member: Annotated[Member, Depends(within_message_limit)]
    ) -> None:
        services.rooms.post(member, body.channel, body.text)

    # shortcut: setting a limit has no rate limit, add one before owners outside
    # the pilot can join.
    @app.put("/api/bills/{bill_id}/limit", status_code=204)
    def set_limit(body: _Limit, member: Mine) -> None:
        services.agreements.set_limit(member, Money(body.paise))

    @app.post("/api/bills/{bill_id}/offers/{offer_id}/approve")
    def approve(offer_id: int, member: Mine) -> dict[str, object] | None:
        return offer_json(services.agreements.approve(member, offer_id))

    @app.post("/api/bills/{bill_id}/offers/{offer_id}/reject")
    def reject(offer_id: int, member: Mine) -> dict[str, object] | None:
        return offer_json(services.agreements.reject(member, offer_id))

    @app.post("/api/bills/{bill_id}/close")
    def close(member: Mine) -> dict[str, object]:
        return settlement_json(services.settlement.record_and_close(member))

    def read_seqs(member: Member) -> tuple[int, int, int]:
        return (
            services.agreements.visible_seq(member),
            services.settlement.visible_seq(member.bill_id),
            services.rooms.visible_seq(member),
        )

    def reread_seqs(session: str, bill_id: str) -> tuple[int, int, int] | None:
        """The newest numbers, or None once the session or membership is gone."""
        person = services.people.person(session)
        member = None if person is None else services.people.member(person, bill_id)
        return None if member is None else read_seqs(member)

    # A dependency, so the first reading is taken before the browser sees the stream open.
    def first_seqs(member: Mine) -> tuple[int, int, int]:
        return read_seqs(member)

    # FastAPI adds the keep-alive comment line after 15 quiet seconds.
    # shortcut: open streams per person are not capped, cap them before the service
    # is reachable from the public internet.
    @app.get("/api/bills/{bill_id}/stream", response_class=EventSourceResponse)
    async def stream(
        bill_id: str,
        request: Request,
        seen: Annotated[tuple[int, int, int], Depends(first_seqs)],
    ) -> AsyncIterator[dict[str, bool] | ServerSentEvent]:
        session = request.cookies[_COOKIE]
        # Firefox fires `open` only once something arrives (Mozilla bug 780396).
        yield ServerSentEvent(comment="open")
        deadline = time.monotonic() + stream_seconds
        while (left := deadline - time.monotonic()) > 0:
            await asyncio.sleep(min(_STREAM_TICK_SECONDS, left))
            try:
                latest = await asyncio.to_thread(reread_seqs, session, bill_id)
            except sqlite3.OperationalError:
                _log.warning("stream ended: the database is unavailable")
                return
            if latest is None:
                return
            if latest != seen:
                seen = latest
                yield {"changed": True}

    return app


def _add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(_ApiError)
    def refused(request: Request, exc: _ApiError) -> JSONResponse:
        return _error(exc.status, exc.code)

    # Replaces FastAPI's handler, which echoes the input back.
    @app.exception_handler(RequestValidationError)
    def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error(422, "invalid")

    @app.exception_handler(HTTPException)
    def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        if exc.status_code == 404:
            return _error(404, "not_found")
        if exc.status_code == 405:
            return _error(405, "not_allowed")
        if exc.status_code == 413:
            return _error(413, "too_large")
        # The rest come from a body that could not be read.
        return _error(422, "invalid")

    @app.exception_handler(OfferClosedError)
    def closed(request: Request, exc: OfferClosedError) -> JSONResponse:
        return JSONResponse({"error": "offer_closed", "status": exc.status}, 409)

    for kind, status, code in _ERRORS:

        def known(
            request: Request, exc: Exception, status: int = status, code: str = code
        ) -> JSONResponse:
            if status == 503:
                _log.warning("request failed with %s", type(exc).__name__)
            return _error(status, code)

        app.add_exception_handler(kind, known)

    @app.exception_handler(Exception)
    def unexpected(request: Request, exc: Exception) -> JSONResponse:
        # A 500 is sent from outside the middleware, so it needs the headers set here.
        response = _error(500, "server")
        _set_headers(response.headers, request.scope["path"])
        return response


def _set_headers(headers: MutableHeaders, path: str) -> None:
    headers.update(_SECURITY_HEADERS)
    # Pages and scripts are asked for again each time, so an update never mixes with old files.
    headers["cache-control"] = "no-store" if path.startswith("/api/") else "no-cache"


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status)
