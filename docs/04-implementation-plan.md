# Implementation Plan

## Implementation Plan

### Keel Farms Sales & Delivery Planning Assistant

### 1. Team and Workstreams

Owner assignments are proposals based on who gravitated where in the Sept 3 meeting; confirm at the first internal meeting. If a fifth member joins, split A into ingestion/resolution versus platform/deploy, or carve prospecting (FR-9) into its own stream.

Shared responsibilities - Integration owner (A): keeps interfaces in 02-Architecture.md current; reviews every cross-workstream PR. - Sponsor liaison (D): runs check-ins, sends the pre-meeting report, tracks sponsor action items. - Report author: rotates weekly for the course status report; the liaison assembles the bi-weekly sponsor report from those.

### 2. Calendar

Fifteen weeks from Sept 3 to Dec 16, 2026. Sponsor check-ins are bi-weekly Thursdays at 11:30 a.m.

### 3. Milestones and Exit Criteria

#### M0 — Foundations (end of week 2, Sep 16)

Repo structure, branch protection, CI running lint/type/test on PRs.

docker compose up brings up Postgres/PostGIS, OSRM (Florida extract), API, web, and seeds synthetic data.

Alembic migrations for the full schema in 02-Architecture.md §4.

Synthetic generator produces 170 accounts, 3 reps, 12 months of visits and invoices, with documented parameters.

Adapter interface defined; MobiSoft and QuickBooks adapters implemented against sample layouts (to be adjusted when real files arrive).

Scope proposal (MVP vs stretch), open questions, and de-identification proposal sent to Clay by Sep 15 for the Sep 17 meeting.

Team working agreements adopted (§6).

#### M1 — Data and Dashboard on real data (end of week 5, Oct 7)

Sponsor’s data drop ingested: MobiSoft 2026, QuickBooks 2025 (and 2026 if provided), ranking sheet, POD tracker, demo schedule.

Entity resolution ≥ 90% of active accounts auto-matched; remaining in review queue with UI.

≥ 95% of active accounts geocoded.

Feature and KPI materialized views refreshing nightly.

Dashboard live with FR-2.1 to FR-2.4 on real data; account table with flags FR-3.1, 3.2, 3.3, 3.5, 3.7.

Baseline KPI values (zero-sale %, revenue/stop) computed and confirmed with sponsor.

Auth with two roles working; audit log recording imports.

#### M2 — Decision engines (end of week 8, Oct 28)

Sale-propensity and order-value models trained on real data with holdout metrics and model cards.

Interval recommender producing intervals for all active accounts; pins supported.

Travel matrix built for all accounts and rep bases.

Stage-1 and stage-2 planner generating a two-week plan for three reps in ≤ 60 s.

Reason codes on every included stop and excluded due account (invariant test passing).

Plan visible in the UI as list and map per rep-day; plan totals shown.

First plan demonstrated to Clay on Oct 29.

#### M3 — Pilot-ready (end of week 11, Nov 18)

Override actions (lock, move, remove, add) with partial re-solve; overrides audited; approval and versioning.

LLM explanations rendered from reason codes with template fallback; weekly per-rep summary.

CSV and PDF export per rep-day.

Admin pages: imports, unmatched queue, settings, reps, chains, users, audit.

Backtest harness v1 with report on ≥ 8 historical weeks.

Deployed to a pilot environment the sponsor can log into.

Security and access recommendation delivered.

Sponsor feedback from Oct 29 incorporated.

#### M4 — Complete (end of week 14, Dec 9)

Two pilot weeks run with the sponsor generating and editing real plans; feedback logged and triaged.

Final backtest report with stated limitations.

Stretch items delivered in priority order as capacity allows (prospecting → demos → Q&A → seasonality → API ingest).

Documentation complete: operator guide, data dictionary, architecture, model cards, deployment runbook, handover checklist.

De-identified demo dataset and presentation prepared.

#### Week 15

Final presentation, sponsor handover session, repository tagged v1.0.

### 4. Task Breakdown by Workstream

Sizes are rough person-days. Tasks marked (crit) are on the critical path.

#### Workstream A — Data & Platform

#### Workstream B — Decision Science

#### Workstream C — Optimization & Planning

#### Workstream D — Application & Experience

### 5. Dependencies and Critical Path

A: schema + synthetic data (W1–2)
   └─► B: features on synthetic (W2)  ─► B: models on real data (W4–6) ─► B: EV + interval (W6–7)
   └─► C: sequencer on synthetic (W2) ─► C: assignment (W3) ─► C: reason codes (W5–6)
   └─► D: auth + metrics + dashboard (W1–4)
A: real data import + entity resolution (W3–4)  ─► M1 (W5)
B: scores + C: planner + D: plan UI  ─► first real plan (W7) ─► M2 (W8)
C: overrides + D: override UI + D: explanations + B: backtest ─► M3 (W11)
A: pilot deploy (W9–10) ─► pilot weeks (W12–13) ─► M4 (W14)

The critical path runs through A in weeks 1–4 (schema, synthetic data, real import, entity resolution). Everything else can absorb a week of slip; A cannot. If real data arrives later than week 3, M1 slips one week and stretch scope contracts — M2 through M4 hold because they were built against synthetic data.

### 6. Working Agreements

Branching. main protected; feature branches ws-a/…, ws-b/… etc.; squash merge via PR.

Reviews. One reviewer minimum; cross-workstream changes reviewed by the integration owner. Interface changes require an update to 02-Architecture.md in the same PR.

Definition of done. Tests pass in CI; migrations included; OpenAPI updated; no real data or secrets; acceptance criteria from the PRD requirement referenced in the PR description.

Cadence. One fixed weekly internal meeting (60 min) plus a short asynchronous Monday update in the team channel: what shipped, what’s next, what’s blocked. Bi-weekly sponsor prep on the Tuesday before each check-in.

Tracking. GitHub Projects board with columns Backlog / This week / In review / Done; every card tagged with workstream and PRD requirement ID.

Data hygiene. Real exports stored only in the sponsor’s Drive and the deployed database. Local copies live outside the repo tree. .gitignore covers data/real/. CI fails on files matching known export names.

### 7. Testing Strategy

### 8. Risk Register

### 9. Sponsor Communication

Cadence. Bi-weekly Thursday 11:30 a.m. check-ins; written progress report emailed the preceding Tuesday.

Report template. Progress since last check-in (by milestone) · Demo or screenshots · Decisions needed from sponsor · Open questions · Sponsor action items · Next two weeks.

Immediate sponsor action items (from Sept 3): upload 2026 MobiSoft, 2025 QuickBooks, rankings, POD tracker, and demo schedule to Drive; email MobiSoft about data access and daily report routing; send the Sep 17 invite.

Team action items: send scope proposal and open questions by Sep 15; deliver security and access recommendation by M3; propose an alternative date for the Thanksgiving-week check-in.

### 10. Week 1 Checklist (Sep 3–9)

☐ Confirm team size and workstream owners; confirm Python as backend language

☐ Create GitHub Projects board; import PRD requirements as cards

☐ A: repo scaffold, Docker Compose, CI, Alembic, first migration

☐ A: start synthetic generator

☐ B: feature specification document; begin features_account_daily SQL

☐ C: OSRM container running on Florida extract; matrix script against synthetic coordinates

☐ D: FastAPI and React scaffolds; auth skeleton; sponsor report template

☐ D: email Clay — thank-you, recap of action items, request for baseline KPI numbers and cost figures, proposed de-identification approach

☐ All: verify DBPR license data availability and format (15 minutes; determines whether FR-9 is realistic)

☐ All: read 01-PRD.md and 02-Architecture.md; log disagreements as issues before the week 2 meeting

| Workstream | Scope | Responsible Member |
| --- | --- | --- |
| A — Data & Platform | Ingestion adapters, schema and migrations, entity resolution, geocoding, synthetic generator, de-identification, nightly jobs, Docker/CI/deploy | - |
| B — Decision Science | Feature builder, sale-propensity and order-value models, depletion estimate, interval recommender, POD-loss detection, backtest harness, prospect grade model (stretch) | - |
| C — Optimization & Planning | OSRM and travel matrix, stage-1 assignment, stage-2 sequencing, constraints, locks and partial re-solve, reason-code generator, plan exports | - |
| D — Application & Experience | API, auth/roles/audit, dashboard, accounts view, plan builder and map, explanation service and LLM gateway, security recommendation, sponsor liaison | - |

| Week | Dates | Sponsor | Milestone |
| --- | --- | --- | --- |
| 1 | Sep 3–9 | Meeting held Sep 3 | Kickoff |
| 2 | Sep 10–16 | Data drop expected | M0 Foundations (Sep 16) |
| 3 | Sep 17–23 | Check-in #2 Sep 17 | Scope sign-off |
| 4 | Sep 24–30 |  |  |
| 5 | Oct 1–7 | Check-in #3 Oct 1 | M1 Data + Dashboard (Oct 7) |
| 6 | Oct 8–14 |  |  |
| 7 | Oct 15–21 | Check-in #4 Oct 15 |  |
| 8 | Oct 22–28 |  | M2 Decision engines (Oct 28) |
| 9 | Oct 29–Nov 4 | Check-in #5 Oct 29 — first generated plan reviewed |  |
| 10 | Nov 5–11 |  |  |
| 11 | Nov 12–18 | Check-in #6 Nov 12 | M3 Pilot-ready (Nov 18) |
| 12 | Nov 19–25 |  | Pilot week 1 |
| 13 | Nov 26–Dec 2 | Check-in #7 — Nov 26 is Thanksgiving; propose Nov 24 or Dec 1 | Pilot week 2 |
| 14 | Dec 3–9 |  | M4 Complete (Dec 9) |
| 15 | Dec 10–16 | Check-in #8 Dec 10 — handover | Final presentation |

| Phase | Task | Size |
| --- | --- | --- |
| W1 | Repo scaffold, Docker Compose, CI pipeline, branch protection (crit) | 2 |
| W1 | Alembic setup; migrations for master, fact, planning, app tables (crit) | 2 |
| W1–2 | Synthetic data generator with seed, grade-correlated behavior, POD churn, seasonality (crit) | 3 |
| W2 | DataSource adapter interface; MobiSoft Excel and QuickBooks CSV adapters against assumed layouts | 2 |
| W2 | Geocoding pipeline (Census batch → Nominatim fallback), status tracking | 1 |
| W3 | Adjust adapters to real file layouts; import sponsor drop (crit) | 2 |
| W3–4 | Entity resolution: normalization, fuzzy matching with geographic tiebreak, alias table, review queue API (crit) | 4 |
| W4 | Ranking, POD tracker, and demo sheet adapters | 1.5 |
| W4 | POD derivation from shelf audits (live/lost/recovered) | 1.5 |
| W4–5 | Nightly scheduler: ingest → resolve → refresh views → score; import history and error reporting | 2 |
| W5 | Drop-folder / upload ingestion for the daily MobiSoft email | 1 |
| W6 | De-identification script; demo dataset build | 1.5 |
| W7–8 | Rep–agent mapping with validity ranges (four agent IDs) | 0.5 |
| W9–10 | Pilot deployment (PaaS or VM), managed Postgres, backups, HTTPS | 2 |
| W11 | Data quality dashboard for admin | 1 |
| W12–13 | MobiSoft API adapter if access granted (stretch); DBPR license adapter (stretch) | 2 |
| W14 | Deployment runbook, data dictionary, handover | 2 |
| Ongoing | Integration reviews, interface changes | — |

| Phase | Task | Size |
| --- | --- | --- |
| W1–2 | Feature specification; features_account_daily SQL against synthetic data (crit) | 3 |
| W2 | KPI view definitions (kpi_rep_week, kpi_account_week) with D | 1 |
| W3 | Exploratory analysis on real data: coverage, gaps, agent mapping, baseline KPIs (crit) | 2 |
| W4 | Zero-sale streak and POD-loss flag logic | 1 |
| W4–5 | Sale-propensity baseline (logistic) with time-based holdout; calibration | 3 |
| W5–6 | Order-value model; depletion / reorder estimate from order cadence | 3 |
| W6 | Gradient-boosted variants; SHAP factors; model registry entries | 2 |
| W6–7 | Expected-value function and interval recommender; settings-driven weights (crit for M2) | 3 |
| W7 | Scoring service API and nightly scoring job with A | 1 |
| W8 | Model cards; metric reporting on holdout | 1 |
| W8–10 | Backtest harness: frozen-week feature builds, plan replay, metrics (crit for M3) | 4 |
| W10–11 | Weight tuning from backtest; document choices | 2 |
| W12–13 | Prospect grade model on non-customer features (stretch); seasonality features (stretch) | 3 |
| W13–14 | Final backtest report with limitations | 2 |

| Phase | Task | Size |
| --- | --- | --- |
| W1 | OSRM container with Florida extract; matrix build script; cache table (crit) | 2 |
| W2 | Stage-2 sequencer: single rep-day VRPTW on synthetic data, fixed seed, time windows, ETA/ETD | 3 |
| W3 | Stage-1 assignment: CP-SAT model with ownership, interval, chain blocked days, rep-day capacity, locks | 4 |
| W4 | Geographic coherence (cluster labels, soft penalty); infeasibility handling and dropped_time_window | 2 |
| W5 | Planner service API contract with D; PlanRequest/Plan Pydantic models; totals computation | 2 |
| W5–6 | Reason-code generator: rules over scores, flags, constraints, solver decisions; coverage invariant tests (crit for M2) | 3 |
| W6–7 | Integrate real scores from B; end-to-end plan on real data; performance tuning to ≤ 60 s (crit) | 3 |
| W8 | Prospect time reservation (FR-5.4); pinned weekday/interval handling | 1 |
| W8–9 | Overrides: lock/move/remove/add semantics; partial re-solve; regression tests (crit for M3) | 4 |
| W10 | CSV, PDF (template), ICS exporters | 2 |
| W11 | Determinism verification across runs and machines; config snapshot | 1 |
| W12–13 | Prospect insertion into plans (stretch); demo recommender scoring and 30-day rule (stretch) | 3 |
| W14 | Planner documentation and parameter guide | 1 |

| Phase | Task | Size |
| --- | --- | --- |
| W1 | FastAPI skeleton, settings, health, OpenAPI; React/Vite/TypeScript scaffold; API client generation (crit) | 2 |
| W1–2 | Auth: sessions, password hashing, role dependency, users table; login UI | 2 |
| W2 | Audit log middleware and API | 1 |
| W2–3 | Metrics endpoints on KPI views; dashboard page with filters and trend charts | 4 |
| W3–4 | Accounts list with flags and filters; account detail timeline | 3 |
| W4–5 | Admin: imports list and upload, unmatched review queue UI, settings, reps, chains | 3 |
| W5 | Send scope proposal; prepare Sep 17 and Oct 1 sponsor reports; security recommendation draft | 1 |
| W6–7 | Plan endpoints; plan builder page: rep-day tabs, ordered list, MapLibre map with route lines (crit for M2) | 4 |
| W7–8 | Explanation service: LLM gateway, input contract, caching, template fallback | 2 |
| W8–9 | Override interactions: lock/remove/move (drag between days), add account; re-optimize; approval flow (crit for M3) | 4 |
| W9–10 | Rep comparison view; SKU view; export buttons | 2 |
| W10 | Security and access recommendation finalized for sponsor | 1 |
| W11 | Pilot onboarding: user creation, operator guide v1, Playwright smoke tests | 2 |
| W12–13 | Plan Q&A endpoint and UI (stretch); prospects and demos pages (stretch) | 3 |
| W13–14 | Pilot feedback fixes; final operator guide; presentation demo script | 3 |

| Layer | What | Tooling |
| --- | --- | --- |
| Ingestion | Idempotency (re-import produces zero new rows); layout drift detection; unmatched routing | pytest with fixture files |
| Entity resolution | Precision/recall on a hand-labeled sample of 50 pairs | pytest |
| Features | SQL view outputs against hand-computed expectations on synthetic data | pytest + Postgres service |
| Models | Time-based holdout metrics logged per version; calibration check | pytest + model registry |
| Planner | Constraint satisfaction (no blocked days, windows respected, capacity), determinism across runs, reason-code coverage invariant, partial re-solve preserves locks | pytest |
| API | Auth and role enforcement; contract tests generated from OpenAPI | pytest + httpx |
| Web | Component tests; Playwright smoke for login → dashboard → generate plan → export | Vitest, Playwright |
| Backtest | Frozen-week leakage test: no feature uses data after the freeze date | pytest |

| # | Risk | Trigger | Response | Owner |
| --- | --- | --- | --- | --- |
| 1 | Data drop arrives after week 3 | No Drive folder by Sep 16 | Liaison follows up Sep 14; continue on synthetic; M1 slips ≤ 1 week; drop stretch item 14 | D |
| 2 | Real file layouts differ substantially from assumptions | Adapter parse errors on real files | Adapter interface isolates change; budget 2 days in W3 | A |
| 3 | Entity resolution below 90% | Match rate after W4 | Manual mapping session with sponsor (30 min); accept lower threshold for 2025 history only | A |
| 4 | QuickBooks access refused | No response by Oct 1 | Request one-time CSV export; MobiSoft alone supports both KPIs | D |
| 5 | Planner exceeds 60 s | Timing test in W7 | Reduce stage-2 time limit; cluster pre-assignment; parallel rep-days | C |
| 6 | Model quality poor on < 1 year of data | Holdout AUC near 0.5 in W5 | Fall back to rule-based propensity (cadence + streak) with same reason-code interface; state in report | B |
| 7 | Sponsor prefers ChatGPT output | Oct 29 feedback | Side-by-side comparison on a held-out week; emphasize determinism, audit, edits | D |
| 8 | Team member unavailable for a stretch (exams, illness) | Missed Monday update two weeks running | Integration owner re-assigns critical-path tasks; stretch items are the buffer | A |
| 9 | Scope creep from stretch items | Stretch work starting before M3 exit | Stretch gated on M3 sign-off at Nov 12 check-in | All |
| 10 | LLM cost or availability | Rendering errors in pilot | Template fallback is default; LLM is an enhancement | D |
