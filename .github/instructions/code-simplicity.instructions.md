---
applyTo: "**"
---

# Simple by Default

**The simplest implementation that is correct and complete wins.**

Remit is at the design stage. Every line of code must earn its place. Overengineering delays a working core and hides the money-safety properties that matter most.

## Structure has to earn its place

| Don't | Until |
|-------|-------|
| Extract a helper | There is a second call site |
| Add a parameter or options object | A caller actually passes something other than the default |
| Introduce an abstraction layer | Two concrete implementations exist and genuinely differ |
| Add a dependency | The standard library and what's already installed can't do it |
| Write a comment | The code cannot be made to say it itself |

## Patterns that keep it small

- **Return early.** Guard clauses beat nested if/else.
- **One source of truth.** Config values, constants, and shared types live in one place. Capability definitions live in the registry, not in agent prompts or adapter code.
- **Derive, don't store.** A second variable that is a function of the first is two values waiting to disagree. An invoice balance is derived from ledger and payment evidence, not stored as a free-standing number.
- **Already-installed before new.** Check `pyproject.toml` or `requirements.txt` before adding a dependency.

## What "simple" never means

Simplicity governs the code you write, never the cases it must handle:

- **Error handling.** ERP, Razorpay, and Mailpit failures, timeouts, and malformed responses surface as typed errors. A failed call is never reported as success.
- **Cleanup.** HTTP sessions and client connections are closed properly.
- **Security.** Server-side approval enforcement and secret redaction are not optional complexity (see `remit-domain.instructions.md`).
- **Tests.** Money, approval, and idempotency tests are not overhead. They are the evidence that the core works.

## Deliver in verifiable steps

Work in the smallest increments that each leave the project runnable and checkable. An interrupted session should cost one step, not a week's work. A large change that has never been tested is not progress.
