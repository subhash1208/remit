---
applyTo: "**"
---

# Task Plan Implementation

Use this when implementing a plan from `.copilot-tracking/plans/` and `.copilot-tracking/details/`. Progress is tracked in `.copilot-tracking/changes/`. These folders are session-local working files. They are not committed unless the user asks.

Remit is at the design stage, so most plans start from the spec at `docs\superpowers\specs\2026-11-12-remit-design.md`. Every plan task cites the spec section it implements.

## 1. Prepare Before Implementing

Before the first task:
- Read the complete plan, every phase, and every checklist item.
- Read the complete changes file. If context is missing, re-read the whole file.
- Read the spec sections the plan cites.
- Identify every existing file the plan names, and check the current structure and conventions.

## 2. Work the Plan in Order

For each unchecked task, in sequence:

1. Read the task's entry in the details file in full.
2. Confirm the task maps to a plan item. If it does not, it is out-of-plan work (see step 4).
3. Implement it completely, following existing patterns. Include the error handling and validation the task needs.
4. Validate against the task's requirements. Fix problems before moving on.
5. Mark the task `[x]` in the plan file.
6. Append the change to the changes file under Added, Modified, or Removed, with a relative path and a one-sentence summary.

**Out-of-plan changes:** if a change diverges from the plan or details, call it out in the changes file under the relevant section, and give the specific reason. Do not make out-of-plan changes silently.

Mark a phase `[x]` only when all of its tasks are `[x]`.

## 3. Quality Bar

- Follow existing conventions. Check `.github\instructions\` for the standing rules.
- Money is integer paise. Money-moving actions go through server-side approval. See `remit-domain.instructions.md`.
- Add tests for new non-trivial logic.
- Do not commit, push, or branch as part of implementation. See `git-safety.instructions.md`.

## 4. Verification Gates

Run the gates the project actually has. Today, none exist (design stage), so record "no gates defined yet: design stage" in the changes file rather than claiming a pass. Once they exist, the gates are:

- `ruff check`
- `mypy`
- `python -m pytest`

## 5. Problem Resolution

- Record the problem clearly in the changes file.
- Try an alternative approach or search before giving up.
- Fall back to existing workspace patterns when external references fail.
- Note unresolved issues in the plan file for follow-up. Do not stop the whole task for one of them unless it blocks the rest.

## 6. Completion

Implementation is complete when every plan task is `[x]`, every cited success criterion is verified, and no implementation errors remain. Only after that, add a Release Summary to the changes file.

## Changes File Template

Create at `.copilot-tracking/changes/YYYYMMDD-task-description-changes.md`. Begin with `<!-- markdownlint-disable-file -->`.

```markdown
<!-- markdownlint-disable-file -->
# Release Changes: {{task name}}

**Related Plan**: {{plan-file-name}}
**Implementation Date**: {{YYYY-MM-DD}}

## Summary

{{Brief description of the overall changes}}

## Changes

### Added

- {{relative-file-path}}: {{one sentence}}

### Modified

- {{relative-file-path}}: {{one sentence}}

### Removed

- {{relative-file-path}}: {{one sentence}}

## Release Summary

**Total Files Affected**: {{number}}

### Verification

- Gates run: {{ruff / mypy / pytest, or "no gates defined yet: design stage"}}
- Spec sections covered: {{section numbers}}

### Deployment Notes

{{Any deployment considerations, or "none: design stage"}}
```
