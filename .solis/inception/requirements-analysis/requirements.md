# Requirements: piece 3, web app

The full text of every rule and interface is `docs/superpowers/plans/2026-12-22-03-web-app.md` ("the plan"). This file gives those rules IDs and settles what the plan leaves open. Where the two seem to differ, the plan wins, except for the items marked **Settled**.

## Intent analysis

Bill 101 is settled from start to finish in a browser, on a phone and a laptop, in three languages, with scripted agents and simulated payment.

## Functional requirements

**FR1 Settlement (plan, task 1)**

- FR1.1 The four changes to existing code: ERP credit entries, `OPEN -> PAID_PENDING_POSTING`, `PaymentLink.short_url`, `Agreements.agreed`.
- FR1.2 `advance` follows the plan's five steps, holds one lock per bill, and repeats nothing.
- FR1.3 `LINK_REQUESTED(seq)` is saved before Razorpay is called; the link is looked up by reference first. A timeout never makes a second link.
- FR1.4 `record_and_close` is for the seller's owner only, records each amount once in both companies, and closes only when both have nothing outstanding.
- FR1.5 Only the buyer's side sees the payment link.
- FR1.6 **Settled:** the first saved step of a settlement holds the offer id, the bill outstanding, both deductions, the bank reference, the reason and `to_pay`. Every later step works from those saved values, not from the current offer.
- FR1.7 **Settled:** two more saved steps, `NOTHING_TO_PAY` and `ESCALATED(reason code)`, so replay reaches every state.
- FR1.8 **Settled:** before every link creation (first, retry or replacement) and before `NOTHING_TO_PAY`, both companies' bills must be submitted, the seller's must still match the offer, and the buyer's outstanding must equal the saved outstanding. Otherwise `ESCALATED` (`bill_changed` or `books_differ`), and no link is made. The check stops once the state is `PAID_PENDING_POSTING`, because our own entries change the bills from then on.
- FR1.9 **Settled:** `Agreements.matches(offer_id, invoice) -> bool` exposes the existing rule (amount, modified, docstatus) for FR1.8, so there is one copy of it.
- FR1.10 **Settled:** `record_and_close` holds the same per-bill lock as `advance` and reads the saved steps inside it. A press on a closed case returns the view. An ERP that rejects an entry as invalid during closing moves the case to `ESCALATED` (`books_differ`); a timeout or retryable error leaves it as it is.
- FR1.11 **Settled:** replay ignores `LINK_REQUESTED` and any repeated `LINK_READY`. A link found `CANCELLED` or `PARTIALLY_PAID` moves the case to `ESCALATED`.
- FR1.11 also covers, **settled:** a link whose amount is not `to_pay` (`link_mismatch`), a link Razorpay no longer finds (`link_missing`), and an expired link that holds any payment (`unexpected_payment`): each escalates and no new link is made. The books are checked before a found link is shown too. `People.add_bill` refuses a bill id over 36 characters, so a link reference always fits.
- FR1.12 **Settled:** `SettlementView` gains `outstanding: Money`, read from the seller's ERP. `paid` is the captured Razorpay amount.

**FR2 One move at a time (plan, task 2)**

- FR2.1 `RoomView` has exactly the plan's fields: no limit, no private message.
- FR2.2 Before an offer is made, a `paid_earlier` amount must match the seller's bank records, counting what other bills' current offers already use of that line.
- FR2.3 Refusals give `payment_not_found` or `over_limit`, with no number. After three in a row the next move becomes `ASK_PEOPLE`.
- FR2.4 Turn rules: no answer to itself, 60 seconds of quiet after its own owner writes, a pause after 6 agent messages in a row, and `ASK_PEOPLE` pauses that agent until its owner writes privately.
- FR2.5 An agent can never approve.
- FR2.6 **Settled:** no agent takes a turn while the bill's current offer is `AGREED`. Only agents make offers, so nothing can replace a deal that is being paid or closed.
- FR2.8 **Settled:** the seller's agent speaks first in an empty room. A move that the rules reject as malformed (bad terms, text too long) is a refusal with `last_refusal = "invalid_move"` and changes nothing; an offer's text is checked before the offer is made. A `SAY` does not reset the count of refusals; an accepted offer or `ASK_PEOPLE` does. `ASK_PEOPLE` without text uses a fixed sentence in the owner's language. The owner is the company's first person.
- FR2.7 **Settled:** for FR2.2, other bills' newest offers count when they are open or agreed. `People` gains `bills_of(company)` and `owner_language(company)` for the runner; `languages` stays.

**FR3 Screens (plan, task 3)**

- FR3.1 The plan's API additions: settlement in the snapshot, `state` in the bill list, the close call, the new `waiting_for` values, the stream watching settlement, the served pages.
- FR3.2 **Settled:** the snapshot and each bill in the list gain `outstanding_paise` and `left_paise`. `left_paise` is the outstanding amount until an offer is agreed, `to_pay` once agreed, and 0 once paid. The stuck total is the sum of `left_paise`. Each message gains `author`: the person's name, or null for an agent. Message ids stay hidden.
- FR3.3 **Settled:** `waiting_for` is `you` for both sides in `ESCALATED`; `nobody` while an agreed offer waits for its link (the page says the payment is being prepared); and `you` when no offer is open and my side's newest private message is from my agent, because it asked a question.
- FR3.4 The screens: stuck bills, bill room with the bar and one next step, only my agent with the limit, join, settled. Under 900 px each is its own view. The bar says "Paid earlier" without a date, because no response carries one.
- FR3.5 **Settled:** the join page asks for the code first. After it, the welcome page shows who sent the bill, the amounts and "Open the bill". Nothing about the company or the amounts shows before the code.
- FR3.8 **Settled:** each bill in the list gains `reason`: a fixed-word key such as `needs_tax_certificate`, or null. It is stored with the bill (`BillSides.reason: str = ""`). The page shows the translated words, or the state when there is no reason.
- FR3.9 **Settled:** `PermissionDeniedError` answers 403 `not_allowed`. Closing in the wrong state answers 409 `not_ready`.
- FR3.6 The page explains an offer that expired or a changed bill in one sentence and reloads the snapshot. It also handles expiry by itself at `expires_at`, because the stream does not report it.
- FR3.7 **Settled:** chat translation is not in this piece. A message is shown as written.

**FR4 Demo (plan, task 4)**

- FR4.1 `uv run python -m remit` starts everything in a new temporary folder and prints one link per person. `REMIT_HOST`, `PORT` and `REMIT_ORIGIN` change the address.
- FR4.2 `/demo/inbox` and `/demo/pay/{link id}` exist only in the app that `demo.py` builds.
- FR4.3 One background thread runs every second: `settlement.advance` for every bill, and `runner.step` for each bill that has a script. **Settled:** that is bill 101 only, because a script is a list of moves for one room. An error in one bill is logged without message text and does not stop the others.
- FR4.6 **Settled:** both ERPs are seeded with the same bill ids and amounts. The payment page posts with `fetch` from a served script file, because a plain form under `no-referrer` sends `Origin: null` and is refused.
- FR4.4 **Settled:** the server gets a graceful shutdown timeout of a few seconds, so open streams do not hold up a stop.
- FR4.5 Pictures at 360, 390, 768 and 1360 px in three languages go to Boss.

## Non-functional requirements

- NFR1 Security: the plan's headers on every page; no `innerHTML`; no inline script or style; the invite stays after `#` and leaves the address bar after joining; no secret, message text or name in logs.
- NFR2 Accessibility: 44 px targets, keyboard use, `aria-live="polite"` for new messages, focus kept after an update, `<html lang>` follows the language, reduced motion respected.
- NFR3 Layout: nothing cut off and no sideways scroll at 360 px in any language.
- NFR4 Reliability: progress survives a restart; every step can be repeated; money is integer paise.
- NFR5 Tests: every test named in the plan exists by that name, and at least 80% of the lines in the new Python files are covered.

## Constraints

No new dependencies, no JavaScript packages, no CDN. Synthetic data. Only `/api/` responses carry `no-store`. `AGENTS.md` hard rules.

## Assumptions

- Fixed words come from the mock-ups; new Hindi and Telugu words are drafts until a native speaker checks them.
- If the font files cannot be downloaded, system fonts are used and that is reported.

## Out of scope

Real AI, real Razorpay, hosting, desktop app, chat translation, CI changes.

## Open questions

None that block the build.
