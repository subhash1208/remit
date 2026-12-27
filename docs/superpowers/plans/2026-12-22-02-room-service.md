# Room service: implementation plan (piece 2)

> **For agentic workers:** implement task by task. Steps use checkbox (`- [ ]`) syntax. Read `2026-12-22-00-roadmap.md` first; its rules apply to every task.

**Goal:** People join a bill's room by link and one-time code, chat with the other side, and chat privately with their own agent, with each side's private messages kept apart.

**Architecture:** `people.py` answers "who is this and which bills are theirs". `rooms.py` stores messages. `api.py` is a thin FastAPI layer that turns a session cookie into a `Member` and calls the other modules. The live stream only says "something changed"; the browser then fetches one snapshot, so privacy is filtered in one place.

**Tech stack:** Python 3.13, FastAPI, uvicorn, `sqlite3`. `httpx` as a development dependency for the test client.

**Spec:** bill rooms design, sections 4 ("Who can talk to whom"), 7 and 10 (R4, R5).

## Review focus

1. A person changes the bill id in the address: they get 404, as if the bill did not exist. (Task 3)
2. Someone guesses codes: locked after 5 wrong tries. (Task 1)
3. The buyer comes back days later on the same link: it still works, with a new code. (Task 1)
4. The other side sends a private message: my live stream stays silent, so I cannot even tell it happened. (Task 3)
5. A message holds HTML, or only spaces, or 5,000 characters: kept as plain text, refused, refused. (Task 2)

---

### Task 1: People, invites and codes

**Files:** Create `src/remit/people.py`, `tests/test_people.py`.

**Interfaces**

Consumes: `Member`, `Side`, `Role` from `remit.agreement`.

Produces:

```python
class Language(StrEnum): EN = "en"; HI = "hi"; TE = "te"

@dataclass(frozen=True)
class Person: id: str; name: str; company: str; language: Language

@dataclass(frozen=True)
class BillSides: bill_id: str; seller: str; buyer: str     # company names

class JoinError(Exception): ...        # one message for every cause

class People:
    def __init__(self, path: Path, *, clock: Callable[[], datetime],
                 send_code: Callable[[Person, str], None]) -> None
    def add_person(self, person: Person) -> None
    def add_bill(self, sides: BillSides) -> None
    def bill(self, bill_id: str) -> BillSides
    def invite(self, person_id: str) -> str                 # secret for the link
    def request_code(self, invite: str) -> None
    def confirm(self, invite: str, code: str) -> str        # session secret
    def person(self, session: str) -> Person | None
    def end_session(self, session: str) -> None
    def set_language(self, person_id: str, language: Language) -> None
    def member(self, person: Person, bill_id: str) -> Member | None
    def bills(self, person: Person) -> tuple[BillSides, ...]
    def languages(self, bill_id: str) -> frozenset[Language]
```

**Rules**

- A person belongs to one company. They are a member of a bill when their company is its seller or buyer. `member` returns `Role.OWNER` with the person's id. It never returns `Role.AGENT`.
- Invite and session secrets come from `secrets.token_urlsafe(32)`. Codes are 6 digits from `secrets.randbelow`. Only SHA-256 hashes are stored. Compare with `hmac.compare_digest`.
- An invite lasts 30 days and can be used again. A session lasts 7 days.
- A code lasts 10 minutes, works once, and dies after 5 wrong tries. A new code cancels the old one. At most 5 codes per invite per hour.
- Every failure raises `JoinError("This link or code did not work. Ask for a new one.")`, whatever the cause.

- [ ] **Step 1 (tester): failing tests.** `test_link_and_code_open_a_session`, `test_wrong_code_is_refused`, `test_sixth_try_fails_even_with_the_right_code`, `test_code_works_once`, `test_code_expires_at_ten_minutes`, `test_new_code_cancels_the_old_one`, `test_sixth_code_in_an_hour_is_refused`, `test_same_link_works_again_with_a_new_code`, `test_invite_expires_at_thirty_days`, `test_session_expires_at_seven_days`, `test_ended_session_is_refused`, `test_member_side_follows_the_company`, `test_stranger_is_not_a_member` (`None`), `test_secrets_are_not_in_the_database_file` (search the file's bytes for the invite, code and session).
- [ ] **Step 2:** `uv run pytest tests/test_people.py -q --color=no` fails with `ModuleNotFoundError`.
- [ ] **Step 3 (implementer):** write the module.
- [ ] **Step 4:** the same command passes.

---

### Task 2: Messages

**Files:** Create `src/remit/rooms.py`, `tests/test_rooms.py`. Modify `src/remit/agreement.py` (add `visible_seq`).

**Interfaces**

```python
class Channel(StrEnum): ROOM = "room"; PRIVATE = "private"

@dataclass(frozen=True)
class Message:
    id: int; bill_id: str; channel: Channel; side: Side; role: Role
    author_id: str; text: str; at: datetime

class Rooms:
    def __init__(self, path: Path, *, clock: Callable[[], datetime]) -> None
    def post(self, member: Member, channel: Channel, text: str) -> Message
    def messages(self, member: Member, channel: Channel) -> tuple[Message, ...]   # oldest first
    def visible_seq(self, member: Member) -> int

# added to Agreements
    def visible_seq(self, member: Member) -> int     # highest event seq this side may see, or 0
```

**Rules**

- `ROOM` messages are visible to both sides. `PRIVATE` messages only to the side that wrote them.
- Text is trimmed at the ends, must not be blank, and is at most 2,000 characters (`InvalidRequestError`).
- Messages use the same append-only table design and triggers as `events` in piece 1.
- `rooms.py` does not import `Agreements`. Chat has no way to reach an approval (R5).

- [ ] **Step 1 (tester): failing tests.** `test_both_sides_read_the_room`, `test_private_message_is_seen_by_one_side_only`, `test_visible_seq_ignores_the_other_sides_private_message`, `test_another_bills_messages_are_not_returned`, `test_blank_and_too_long_text_is_refused` (`"  \n"`, 2,001 characters), `test_html_and_telugu_text_is_kept_exactly`, `test_messages_cannot_be_edited_or_deleted`, `test_agreement_visible_seq_ignores_the_other_sides_refusal`.
- [ ] **Step 2:** run, see them fail. **Step 3 (implementer):** write it. **Step 4:** run, see them pass.

---

### Task 3: The web service

**Files:** Create `src/remit/api.py`, `tests/test_api.py`. Modify `pyproject.toml`, `uv.lock` (`uv add fastapi uvicorn`; `uv add --dev httpx`).

**Interfaces**

```python
@dataclass(frozen=True)
class Services: people: People; rooms: Rooms; agreements: Agreements

def create_app(services: Services, *, origin: str, stream_seconds: float = 300) -> FastAPI
```

| Call | Body | Returns |
|---|---|---|
| `POST /api/join` | `{invite}` | 204; sends a code |
| `POST /api/join/confirm` | `{invite, code}` | 204; sets the session cookie |
| `POST /api/leave` | | 204; ends the session |
| `GET /api/me` | | `{name, company, language}` |
| `PUT /api/me/language` | `{language}` | 204 |
| `GET /api/bills` | | the person's bills, each with `bill_id`, `other_company`, `offer`, `waiting_for` |
| `GET /api/bills/{id}` | | the snapshot below |
| `POST /api/bills/{id}/messages` | `{channel, text}` | 201 |
| `PUT /api/bills/{id}/limit` | `{paise}` | 204 |
| `POST /api/bills/{id}/offers/{offer_id}/approve` or `/reject` | | the offer |
| `GET /api/bills/{id}/stream` | | server-sent events |

Snapshot: `{bill_id, my_side, my_company, other_company, offer, limit_paise, room: [...], private: [...], history: [...], waiting_for}`. Money is integer paise in fields ending `_paise`. `waiting_for` is `"you"`, `"other"` or `"agents"`: with an open offer, `you` if my side has not approved, else `other`; with no open offer, `agents`.

**Rules**

- Cookie `remit_session`: `HttpOnly`, `SameSite=Strict`, `Path=/`, `Secure` when `origin` is https.
- Every write must carry an `Origin` header equal to `origin`, else 403.
- No session: 401. Not a member, or unknown bill: 404 with the same body.
- Errors return `{"error": "<code>"}`: `JoinError` 400 `join_failed`; `InvalidRequestError` 422 `invalid`; `OfferClosedError` 409 `offer_closed` plus `status`; `StaleOfferError` 409 `bill_changed`; `AlreadyAgreedError` 409 `already_agreed`. No exception text is sent.
- At most 30 messages per person per minute: 429 `too_fast`. Held in memory with a `shortcut:` comment.
- The stream checks `(rooms.visible_seq, agreements.visible_seq)` once a second and sends `{"changed": true}` when it moves, plus a comment line every 15 seconds. It ends after `stream_seconds`, or when the session is no longer valid; the browser reconnects by itself.
- Only `api.py` turns a request into a `Member`.

- [ ] **Step 1 (tester): failing tests**, using `fastapi.testclient.TestClient`: `test_join_then_read_my_bills`, `test_no_session_is_401`, `test_other_bill_is_404_like_a_missing_one` (equal bodies), `test_snapshot_never_holds_the_other_sides_private_data` (post private messages, a limit and a refused offer on one side; none of their text or numbers appear in the other side's response body), `test_write_from_another_site_is_403`, `test_typing_approved_changes_nothing` (R5: post `"approved"`, the offer stays `OPEN` with no approvals), `test_both_owners_approve_over_http`, `test_changed_bill_returns_bill_changed`, `test_message_limit_is_429`, `test_stream_reports_a_room_message`, `test_stream_is_silent_for_the_other_sides_private_message` (short `stream_seconds`), `test_error_body_has_no_exception_text`, `test_cookie_flags`.
- [ ] **Step 2:** run, see them fail. **Step 3 (implementer):** write it. **Step 4:** run, then the full gates.
- [ ] **Step 5 (reviewer):** one review of the whole piece, with special attention to privacy and login.

Proposed commit: `feat(rooms): add bill rooms with invites, private chats and live updates`
