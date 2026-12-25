"""The web layer: turns a session cookie into a `Member` and calls the other modules."""

import asyncio
import logging
import sqlite3
import threading
import time
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.types import Message as ASGIMessage

from remit.agreement import (
    Agreements,
    AlreadyAgreedError,
    Event,
    EventKind,
    Member,
    Offer,
    OfferClosedError,
    OfferStatus,
    Side,
    StaleOfferError,
)
from remit.errors import InvalidRequestError, UpstreamError
from remit.money import Money
from remit.people import SESSION_LIFETIME, JoinError, Language, People, Person, member_on
from remit.rooms import Channel, Message, Rooms

_COOKIE = "remit_session"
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

        async def send_uncached(message: ASGIMessage) -> None:
            if message["type"] == "http.response.start" and scope["path"].startswith("/api/"):
                MutableHeaders(scope=message)["cache-control"] = "no-store"
            await send(message)

        headers = Headers(scope=scope)
        length = headers.get("content-length", "")
        if (
            scope["method"] not in ("GET", "HEAD", "OPTIONS")
            and headers.get("origin") != self._origin
        ):
            await _error(403, "wrong_origin")(scope, receive, send)
        # Refused here because the library's limit lets a route that reads no body act first.
        elif length.isdecimal() and int(length) > _MAX_BODY:
            await _error(413, "too_large")(scope, receive, send)
        else:
            await self._app(scope, receive, send_uncached)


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
            assert member is not None  # bills() returns only the person's company's bills
            offer = services.agreements.current(member)
            listed.append(
                {
                    "bill_id": sides.bill_id,
                    "other_company": sides.buyer if member.side is Side.SELLER else sides.seller,
                    "offer": _offer_json(offer),
                    "waiting_for": _waiting_for(member, offer),
                }
            )
        return listed

    # shortcut: a snapshot returns the whole history, page it when bills gather
    # thousands of messages or events.
    @app.get("/api/bills/{bill_id}")
    def snapshot(person: Me, member: Mine) -> dict[str, object]:
        sides = services.people.bill(member.bill_id)
        offer = services.agreements.current(member)
        history = services.agreements.history(member)
        limits = [
            event.amount
            for event in history
            if event.kind is EventKind.LIMIT_SET and event.side is member.side
        ]
        room, private = (
            [_message_json(m) for m in services.rooms.messages(member, channel)]
            for channel in (Channel.ROOM, Channel.PRIVATE)
        )
        return {
            "bill_id": member.bill_id,
            "my_side": member.side,
            "my_company": person.company,
            "other_company": sides.buyer if member.side is Side.SELLER else sides.seller,
            "offer": _offer_json(offer),
            "limit_paise": limits[-1].paise if limits and limits[-1] is not None else None,
            "room": room,
            "private": private,
            "history": [_event_json(event) for event in history],
            "waiting_for": _waiting_for(member, offer),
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
        return _offer_json(services.agreements.approve(member, offer_id))

    @app.post("/api/bills/{bill_id}/offers/{offer_id}/reject")
    def reject(offer_id: int, member: Mine) -> dict[str, object] | None:
        return _offer_json(services.agreements.reject(member, offer_id))

    def read_seqs(member: Member) -> tuple[int, int]:
        return services.agreements.visible_seq(member), services.rooms.visible_seq(member)

    def reread_seqs(session: str, bill_id: str) -> tuple[int, int] | None:
        """The newest numbers, or None once the session or membership is gone."""
        person = services.people.person(session)
        member = None if person is None else services.people.member(person, bill_id)
        return None if member is None else read_seqs(member)

    # A dependency, so the first reading is taken before the browser sees the stream open.
    def first_seqs(member: Mine) -> tuple[int, int]:
        return read_seqs(member)

    # FastAPI adds the keep-alive comment line after 15 quiet seconds.
    # shortcut: open streams per person are not capped, cap them before the service
    # is reachable from the public internet.
    @app.get("/api/bills/{bill_id}/stream", response_class=EventSourceResponse)
    async def stream(
        bill_id: str,
        request: Request,
        seen: Annotated[tuple[int, int], Depends(first_seqs)],
    ) -> AsyncIterator[dict[str, bool]]:
        session = request.cookies[_COOKIE]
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
        return _error(500, "server")


def _error(status: int, code: str) -> JSONResponse:
    # no-store here too: a 500 is sent from outside the middleware.
    return JSONResponse({"error": code}, status, {"cache-control": "no-store"})


def _waiting_for(member: Member, offer: Offer | None) -> str:
    if offer is None or offer.status is not OfferStatus.OPEN:
        return "agents"
    return "other" if member.side in offer.approved_by else "you"


def _offer_json(offer: Offer | None) -> dict[str, object] | None:
    if offer is None:
        return None
    return {
        "id": offer.id,
        "outstanding_paise": offer.outstanding.paise,
        "paid_earlier_paise": offer.terms.paid_earlier.paise,
        "bank_reference": offer.terms.bank_reference,
        "taken_off_paise": offer.terms.taken_off.paise,
        "reason": offer.terms.reason,
        "to_pay_paise": offer.to_pay.paise,
        "made_by": offer.made_by,
        "expires_at": offer.expires_at.isoformat(),
        "status": offer.status,
        "approved_by": sorted(offer.approved_by),
    }


def _message_json(message: Message) -> dict[str, str]:
    return {
        "side": message.side,
        "role": message.role,
        "author_id": message.author_id,
        "text": message.text,
        "at": message.at.isoformat(),
    }


def _event_json(event: Event) -> dict[str, object]:
    return {
        "at": event.at.isoformat(),
        "kind": event.kind,
        "side": event.side,
        "role": event.role,
        "actor_id": event.actor_id,
        "offer_id": event.offer_id,
        "amount_paise": None if event.amount is None else event.amount.paise,
    }
