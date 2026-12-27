---
title: Simple by Default
inclusion: always
---

# Simple by Default

**The simplest implementation that is correct and complete wins.**

Remit is in its design stage. Every line of code must earn its place, and the design spec at `docs\superpowers\specs\2026-11-12-remit-design.md` is the scope boundary. Build what the spec requires, not what it might someday need.

## Structure has to earn its place

| Don't | Until |
|-------|-------|
| Extract a helper | There is a second call site |
| Add a parameter or options object | A caller actually passes something other than the default |
| Introduce an abstraction layer | Two concrete implementations exist and genuinely differ |
| Add a dependency | The standard library and what's already in `pyproject.toml` can't do it |
| Write a comment | The code cannot be made to say it itself |

## Patterns that keep it small

- **Return early.** Guard clauses beat nested if/else.
- **One source of truth.** Config values, constants, and shared types (including the `Money` type) live in one place.
- **Derive, don't store.** A second variable that is a function of the first is two values waiting to disagree.
- **Already-installed before new.** Check `pyproject.toml` before adding a dependency.

## What "simple" never means

Simplicity governs the code you write, never the cases it must handle:

- **Error handling.** ERP and Razorpay calls time out, webhooks arrive twice, and MCP tool calls fail. Handle each one explicitly.
- **Money.** Amounts are integer paise. Never use floats for money.
- **Cleanup.** HTTP sessions and MCP connections are closed properly.
- **Security.** Server-side approval for money-moving actions, secret redaction, and synthetic-only data are not optional complexity.
- **Tests.** Tests for money arithmetic, approval gating, and idempotency are not overhead. Run them with `python -m pytest` once code exists.

## Deliver in verifiable steps

Work in the smallest increments that each leave the project runnable. An interrupted session should cost one step, not a design's worth of work. A large change that has never been tested is not progress.
