# Handoff

Updated 2026-10-12.

## Goal

1. Daily routes on the Routes page (sponsor request from Clay Keel, 2026-10-12: drivers need the weekly route broken into daily routes).
2. Detailed Design submission due 2026-10-18 (DDD, PPT, SRS v2, timesheet, video).

## Current state

- `main` (pushed, `51fab6d`): live on the hosted demo.
- PR #47 `feature/accounts-management-tab`: Manage Accounts tab. Ready for review.
- PR #48 `perf/routes-load`: Routes page speed-up (839 queries down to 38). Ready for review.
- `feature/daily-routes` (local, branched from `perf/routes-load`, NOT committed): daily routes. 288 backend tests, 142 frontend tests, ruff, oxlint and build all pass. Clicked through in a browser.

## Files touched (uncommitted, on feature/daily-routes)

- backend: `app/db/models.py`, `app/db/seed.py`, `app/services/routing.py`, `app/services/manager_control.py`, `app/api/routes/plans.py`, `tests/test_manager_control.py`
- frontend: `src/types.ts`, `src/api.ts`, `src/index.css`, `src/components/WeekPlanView.tsx`, `src/components/WeekPlanView.test.tsx`

## What changed

- `RoutePlanStop` gets `day_date` and `original_day_date`. The route engine already assigned days; the saved plan and the Routes page were dropping them.
- Plan and suggestion responses carry `day`, `day_date`, `day_label`, `day_stop_order` per stop and `days_by_rep` (per-day stops, miles, revenue, the rep's usual max stops, usual-work-day flag, per-day road path).
- Miles are measured per day from Keel Farms, not as one chain through the week.
- Editing: move a stop to another day (`PATCH ... {day_date}`), Up/Down stay within a day, add a stop on a chosen day (default: the rep's lightest remaining work day), re-optimize re-orders each day separately.
- Routes page: day headers with totals, day pills that filter the list, map, totals and CSV, warnings for a heavy day or a day the rep is usually off, CSV has a Day column and per-day stop numbers.
- "N moved vs. the suggestion" is now the fewest stops actually moved (was inflated by stops that only shifted).
- Demo seed: visits were all on one weekday, so every rep looked like a one-day-a-week, 70-stop driver. Now spread Monday to Friday.

## What failed / gotchas

- Bash heredocs containing an apostrophe fail in this tool. Write scripts with the Write tool, then run them.
- The day split is decided by `_plan_days` in `routing.py`; tests must read the split from the plan, not assume sizes.
- New columns and no migrations: local databases need a rebuild. The hosted demo reseeds on every deploy.
- Docker Desktop will not start on this machine; use `DATABASE_URL=sqlite:///./x.db` locally.
- On Windows, the OSRM availability check costs about 2 seconds every 30 seconds when OSRM is off.
- Ask Jackson before every commit; no Claude co-author line. He runs `git push origin main` himself if the classifier blocks it.

## Next steps

1. Get Jackson's OK, commit `feature/daily-routes`, push, open a PR (base it on `main` after #48 merges, or note it is stacked on #48).
2. Reply to Clay (draft given to Jackson in chat).
3. Detailed Design: templates and `week5_keelfarms.zip` are in `C:\Users\BoppJ\Downloads`. Week 5 instructor feedback to fix in SRS v2: specs not in proper format, each spec must link to its requirement, add NFRs, assumptions, data privacy, references in APA or IEEE, explain the purple text, effort hours were low (82 vs about 200 expected). AI-assisted sections must be marked.
4. Not built: a printable per-driver day sheet; overflow stops (due but past a rep's weekly capacity) only appear in the "come due but not in this plan" notice.
