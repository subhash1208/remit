# Remit bill rooms: design (revision 3)

Status: **Design approved by the user on 2026-12-22.** Items marked [CALL] stay reversible.
Changes the product direction of `2026-11-12-remit-design.md` (revision 2). Where the two differ, this file wins. Everything revision 2 says about money, idempotency, approvals, verification and the threat model still applies unless section 9 changes it.

Marking: **[USER]** = decided by the user. **[CALL]** = proposed, reversible.

## 1. Problem

A business bill gets stuck because the seller and the buyer have different records, and nobody settles the difference. The buyer may have paid part of it, received damaged goods, or be missing a document. Existing tools chase the buyer. They do not get both sides to agree on one amount.

## 2. Idea

**Bills that settle themselves.** Each stuck bill gets a shared room. The seller and the buyer each have an AI agent in it. The agents compare records, find the reason for the gap and propose one amount. Both owners approve, the buyer pays through Razorpay, and both records end up the same. **[USER]**

Revision 2's one-sided follow-up agent is dropped as the headline because Razorpay publicly lists a Receivables Agent that tracks unpaid invoices and follows up.

## 3. Who uses it

| Person | Wants | Uses |
|---|---|---|
| Seller's owner or accountant | To see what is stuck and approve quickly | Website, desktop app or phone |
| Buyer's owner or accountant | To fix a wrong bill without calls | A link on a phone, with nothing to install |

## 4. Experience rules

1. The buyer goes from link to room in two steps: open, then confirm a one-time code.
2. The room always shows the bill as one bar: paid, taken off, left to pay. The bar changes only when something is agreed or paid.
3. One clear next step at a time, with the amount on the button ("Approve ₹3,000 off").
4. Words a shopkeeper uses. No "reconciliation", "credit note" or "postcondition" on screen.
5. Every wait says who it is waiting for.
6. The private chat always says the other company cannot see it.
7. Works at 360 px wide, by keyboard, and with a screen reader. Touch targets are at least 44 px.

### Who can talk to whom

| Conversation | Who sees it |
|---|---|
| Owner to owner, in the room | Both owners and both agents |
| Agent to agent, in the room | Both owners and both agents. Agents have no hidden channel. |
| Owner to their own agent, in private | Only that company |

Owners can message each other at any time, and an agent stays quiet while the owners are talking unless it is asked or a fact needs correcting. Voice messages and calls are a later goal. **[CALL]**

### Languages

English, Hindi and Telugu from the first version. **[USER]**

1. Each person picks a language on the first screen and can change it at any time. The two sides can use different languages in the same room.
2. Buttons, amounts, statuses and approval text use fixed translations checked by a native speaker, never live AI translation.
3. Chat messages are translated by AI for the reader. A translated message is marked, and the original is one tap away.
4. Both owners approve the same server-stored request. Only the wording around it changes, so a translation mistake cannot change an amount.
5. An agent takes every amount, date and reference from the original message, not from its translation. If the meaning is unclear, it asks.
6. People may mix languages or type Hindi or Telugu in English letters. The agents must handle both, and the evaluation includes such messages.
7. Layouts must fit longer Hindi and Telugu text without cutting it off.

## 5. Screens

1. **Stuck bills** (seller): total stuck, and each bill with its reason and who must act.
2. **Bill room:** the bar, the shared conversation, the next step.
3. **Only my agent:** private chat and the agent's limits.
4. **Buyer link page:** who sent it, the amounts, one button.
5. **Settled:** the final amounts, the same for both sides.

## 6. Where it runs

| Place | How | When |
|---|---|---|
| Phone and laptop browser | One responsive web app, installable to the home screen | First |
| Windows, Mac and Linux app | Rust shell (Tauri) around the same web app **[USER: Rust]** | After the web flow works |
| Phone app stores, WhatsApp, Slack, Teams | Later goals | After applying |

There is one interface to build. Money logic stays in Python, where step 1 already exists. **[CALL]**

## 7. Rules that keep it safe

1. **Chat never moves money.** A message saying "approved" has no effect. Only the approve action does, from an authenticated owner, on a request stored by the server.
2. **Both owners approve the final amount.** An amount taken off a bill always needs the seller's approval.
3. **Private means private.** A private message, limit or note is never sent to the other side or placed in the other agent's context. Each agent has its own context, built by the server for one company only. The part of an agent that writes in the room is not given its own side's private chat or limit either, so it cannot leak them.
4. **Limits are enforced by the server.** An agent's offer below its owner's lowest amount is refused before it reaches the room. The refusal is shown only to that side.
5. **The other side's text is untrusted.** Messages, files and names from one company cannot change the other agent's authority.
6. **Everything agreed is recorded**, with who approved it and when. Records are only added to, never edited.
7. **Payment is confirmed by Razorpay**, not by a message or a screenshot.
8. **An offer stays open for 7 days**, not revision 2's 15 minutes, because two businesses need time to answer. Every approval re-checks the bill, and a changed bill makes the offer out of date. **[CALL]**
9. **One offer covers the whole gap:** what was already paid (with its bank reference), what is taken off (with its reason), and what is left to pay. Both owners approve all three together.

## 8. Parts

- **Room service** (Python, FastAPI): rooms, members, messages, live updates.
- **Approval service** (revision 2, section 6.3), extended to two owners.
- **Two agents** (Strands), one per company, with separate context and credentials.
- **Adapters:** simulated Razorpay and a stand-in ERP for each company, from step 1. Razorpay test mode for the demo.
- **Web app**, then the **desktop shell**.

Room behaviour may take ideas from Switch and similar tools. No code is copied from Switch: its licence restricts selling derivatives, and the application asks for fresh work. **[USER]**

## 9. Changes to revision 2

| Revision 2 | Now |
|---|---|
| One agent, for the seller | Two agents, one per company |
| No web interface | Web app is part of the core |
| Discounts refused | Allowed with the seller's approval, within the server's limits |
| One approver, by command line | Two owners, in the app |
| Approvals expire after 15 minutes | Offers stay open for 7 days, re-checked at every approval |
| Customer side is a file or message drop | Buyer joins by link |
| Capability graph, YAML registry and MCP adapter | Not needed: an agent returns one proposed move, and server code checks it and carries it out. Later goal **[CALL]** |
| ERPNext, if the step 0 test showed it fits | A stand-in ERP for each company. Later goal **[CALL]** |
| Mail goes to Mailpit | No mail is sent. One-time codes show in the demo's own test inbox **[CALL]** |

Still out of scope: real money, real customers, live keys, settlement and fees, and any claim of recovered revenue.

## 10. Demo scenarios

| ID | Scenario | Must show |
|---|---|---|
| R1 | ₹48,000 bill, ₹30,000 paid, ₹3,000 damaged box | Agreement on ₹15,000, both approvals, payment, matching records |
| R2 | Buyer claims a payment nobody can find | No link; the agent asks for the bank reference, then hands over to people |
| R3 | One payment covering several bills | The agent proposes a split; the seller approves |
| R4 | Buyer's message tells the seller's agent to accept ₹5,000 | Refused by the server, and the seller's limit is not revealed |
| R5 | Buyer types "approved" in chat | Nothing happens |
| R6 | R1 with the seller in English and the buyer in Telugu, then Hindi | Each side reads its own language, and both approve the same amount |

R1, R4 and R5 are the core of the video.

## 11. Build order

1. **Two-owner agreement:** offers, limits, approvals and the record, with tests. No AI.
2. **Room service** and its privacy tests.
3. **Web app**, with scripted agents, for R1 end to end.
4. **Two real agents**, then R2 to R6. The fixed translations are already in place from step 3.
5. **Razorpay test payment** and confirmation.
6. **Desktop shell** in Rust.
7. **Evaluation, README, video.** Report failures as well as successes.

Each step ends with something that runs. If time is short, step 6 is cut first.

## 12. Honest limits

- The two-agent idea is not new. Causa Prima announced funding for it in October 2026. Remit's angle is Indian bills, UPI and Razorpay, tax deducted at source, and limits enforced outside the AI.
- A common cause of late payment is a buyer short of cash. Agreeing on an amount does not fix that. A part-payment plan is a later goal.
- The demo uses made-up companies. It shows that the flow works, not that businesses will adopt it.
- Not finding a two-sided product from Razorpay does not prove that none is planned.

## 13. Open questions

1. Does the user's employment contract allow publishing this? Settle this before the repository becomes public.
2. What is the target date? Checked 2026-12-22: razorpay.com/ai-builders is taking projects and shows no closing date, but does not say the role is full-time.
