# Historical handoff for PR #65

This records the state when PR #65 landed. For the current installation and
recovery procedure, see [Operations](docs/operations.md).

Updated 2026-10-24.

## Goal

Land Reefat's Mobisoft import stack on `main` after the Week 8 design review, so the team works off `main` again.

## Current state

- Done. PRs #51-#65 are merged into `main` (head `7a3be5e`), oldest first, as merge commits.
- CI on `main` passes. Vercel production and the Render backend both run `7a3be5e`: `/api/health` is ok, `/api/reps` answers, and import routes return 403 on the demo (#65, `ALLOW_DATA_IMPORTS`). The live site loads with no console errors; Imports and Data Sources are hidden on the demo, and Assistant stays hidden there as before (needs local Ollama).
- Tests on `main`: 469 backend, 172 frontend; `npm audit` clean.
- Week 8 submission is done (finals in `Desktop\Detailed Design Week 8\`).

## Files touched (this session, landed via #65)

- `backend/app/db/rebuild_local.py`, `services/grading.py`, `services/grade_history.py`, `services/recommendation.py`, and their tests
- `frontend/package.json`, `frontend/package-lock.json`

## What changed

- `de60d58`: rebuild restores pins and grade history by `mobisoft_code` (by name only if unique, else reported missing); `latest_grade_states(as_of=...)` reads only records on or before the grading date.
- `137f308`: vite 8.3.5, vitest and @vitest/ui 5.0.5. A new high-severity vite advisory had made CI's `npm audit --audit-level=high` fail on every branch.

## What failed / gotchas

- Claude Code auto mode denies `gh pr merge` and commits ("Merge Without Review"); run merges outside auto mode.
- `git worktree remove` fails on `node_modules` paths ("Filename too long"); delete with PowerShell `Remove-Item -LiteralPath "\\?\<path>"`.
- Vercel blocks preview builds for commits authored outside the account (Reefat's PRs show a red "Vercel" check); production deploys from `main` are fine.

## Follow-up items recorded at the time

1. Rameesha: pull `main` and branch off it. Suggested: S-4.11 locked-stop edit protection, or add the QuickBooks sales export and customer list to the new Imports tab.
2. Dependabot: #66 (React 19.3.1) and #67 (SQLAlchemy 2.1, FastAPI 0.143, pydantic 2.14) were tested on the new `main` and merged (`main` = `b458a18`, CI green). #68 would have downgraded vite below the security fix; `@dependabot recreate` was requested, so review the rebuilt PR.
3. Reefat's #41 (Alembic) is obsolete; ask him before closing it.
4. Update the design doc and SRS for what #51-#65 changed (visit = account-day, TBD grade, grade history, Imports and Reps screens).
5. Ask Clay: how drivers get their routes today; which days each rep works (A4).
6. Rotate the Render database password that was pasted in chat earlier.
7. Ask Jackson before every commit; no Claude co-author line.
