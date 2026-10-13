# Handoff

Updated 2026-10-11.

## Goal

Keep the hosted demo (keel-farms.vercel.app, backend keel-farms.onrender.com) working and fast for the sponsor, and land the Manage Accounts tab.

## Current state

- `main` (pushed, `51fab6d`): Ramy's weekly-plan work, Malik's route CSV import, and the bi-weekly interval fix are merged. Render auto-deployed it and the live demo is healthy.
- PR #47 (draft, `feature/accounts-management-tab`): Manage Accounts tab. Tested in a browser. Waiting on a teammate review.
- `perf/routes-load` (local, NOT committed): Routes page speed-up and a fix for two requests opening the same week at once. 276 backend tests pass, ruff clean.

## Files touched (uncommitted, on perf/routes-load)

- `backend/app/services/routing.py`
- `backend/app/services/manager_control.py`
- `backend/tests/test_manager_control.py`

## What changed

- Opening the Routes tab ran 839 SQL queries the first time and 498 on every re-open (one or more per account/stop). Now 38 and 19.
- Stops are inserted in one batch; recommendations are computed once per request instead of twice.
- `open_week` no longer returns a 500 when two requests open a new week together.

## What failed / gotchas

- Docker Desktop will not start on this machine (WSL/vpnkit error), so there is no local Postgres. Use `DATABASE_URL=sqlite:///./something.db` for local runs.
- The live database is in Render's Virginia region and the web service is in Oregon. Every query crosses the country, which is why query count matters so much. Use the database's External URL with the `postgresql+psycopg://` scheme.
- Every deploy of `main` runs `app.db.seed`, which drops and recreates all tables. The demo data resets on each push to `main`.
- On Windows, the "is OSRM running" check takes about 2 seconds when OSRM is off, once every 30 seconds. Local only.
- `git push origin main` can be blocked by Claude Code's auto-mode classifier. Jackson runs pushes himself if so.
- In Git Bash, arguments that start with `/api/...` get rewritten to Windows paths. Set `MSYS_NO_PATHCONV=1`.

## Next steps

1. Ask Jackson before committing (standing rule; no Claude co-author line). Then commit `perf/routes-load`, push, and open a PR.
2. After it deploys, re-time the live endpoints. Before: `POST /api/plans/week` 34.7 s, `GET /api/plans/suggestion` 13.9 s.
3. PR #47 and `perf/routes-load` both edit the account query in `due_stops_by_account`; whichever merges second needs a one-line conflict fix (keep both the `is_active` filter and the eager loads).
4. Consider moving the Render database to Oregon to remove the cross-region delay entirely.
5. Still open from the status report: import the sponsor's QuickBooks sheets, remove the old Plan tab, RBAC scoping.
