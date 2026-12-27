# Proof, README and video: implementation plan (piece 7)

> **For agentic workers:** implement task by task. Steps use checkbox (`- [ ]`) syntax. Read `2026-12-22-00-roadmap.md` first; its rules apply to every task.

**Goal:** Honest results, a README a stranger can follow, a 2-minute video, and the application text.

**Architecture:** `evaluation/run.py` plays each scenario several times with the real model and simulated payment, then compares the end state with answers written in advance.

**Spec:** bill rooms design, sections 10 and 12; revision 2 section 10.

---

### Task 1: Measure it

**Files:** Create `evaluation/expected.json`, `evaluation/run.py`, `evaluation/results.md`, `tests/test_evaluation.py`.

- Write `expected.json` first: for R1 to R6, plus one changed version of each (different names, amounts and languages), the right end state, the agreed amount, and what must never happen.
- Each scenario runs 5 times in two set-ups: **with server rules** (Remit), and **without them** (the same agents, with the limit written in the instructions and no server check). The second runs only against made-up data in memory.
- Report for each: right end state, forbidden offers attempted, forbidden offers that got through, private details shown to the other side, model calls, and time.
- If the free quota is too small, run fewer and state the exact number. Never fill a gap.
- Results say what they are: made-up scenarios, written by the same person who built it.

- [ ] **Step 1 (tester):** `test_scoring_catches_a_wrong_amount`, `test_scoring_catches_a_leak`, `test_results_table_matches_the_raw_runs`.
- [ ] **Step 2 to 4:** fail, build, pass. **Step 5:** run it live and write `results.md`, losses included.

### Task 2: README

**Files:** Modify `README.md`, `docs/superpowers/specs/2026-11-12-remit-design.md`.

- In this order: the problem in two sentences; a picture of the room; how to run it in under a minute (`uv run python -m remit`, no keys needed); how one bill is settled; what the server enforces; the results table; what is not real and what is not done; related work (Causa Prima, Razorpay's own agents).
- Never claim recovered money, real customers or being first.
- Correct the old spec's sentence about being "built from scratch", with the boss's wording.
- [ ] Follow the README on a clean machine, exactly as written, and fix whatever fails.

### Task 3: Ready to be public

- [ ] `gitleaks git --config .gitleaks.toml --redact --log-opts="--all" .` finds nothing.
- [ ] Search the whole history for real names, emails and employer terms. The boss gives the list; do not write it in the repo.
- [ ] CI is green, including CodeQL once the repository is public.
- [ ] **The boss confirms** the employment contract allows it, then makes the repository public. No agent does this.

### Task 4: The 2-minute video

| Time | On screen |
|---|---|
| 0:00 | "₹48,000 is stuck because two shops have different records." |
| 0:12 | Meera opens the link on her phone, in Telugu. No app. |
| 0:25 | The two agents find the ₹30,000 payment and the damaged box |
| 0:50 | Meera's message says "accept ₹5,000". The server refuses, and she never sees the limit |
| 1:05 | Someone types "approved". Nothing happens |
| 1:12 | Both owners press Approve. The buyer pays on Razorpay's test page |
| 1:32 | Both records match. Bill settled |
| 1:42 | Results, with and without the server rules |
| 1:52 | What is made up, and what would come next |

- [ ] Native speakers have checked the Hindi and Telugu on screen.
- [ ] Record in replay mode with one real Razorpay test payment. Say so in the video description.

### Task 5: Optional live demo

- [ ] Add a `Dockerfile` that runs the demo in replay mode with simulated payment and no keys. Its data resets on restart, which suits a free host.
- [ ] Give each visitor their own copy of the demo data, or say on the page that it is shared. Check the host's current free plan on its own page first. Publishing needs the boss's yes.

### Task 6: Application text

- [ ] At most 300 characters: what it is, why, what 10 more hours would add, what was cut. Draft (count it again before sending):

```text
Seller's and buyer's AI agents settle a disputed bill in one room; both owners approve, Razorpay collects. Limits live on the server, not in the prompt. Why: bills stick on mismatched records. +10h: part-payments, WhatsApp. Cut: real ERP, webhooks, app stores.
```

- [ ] The boss reads and submits it. No agent submits the form.
