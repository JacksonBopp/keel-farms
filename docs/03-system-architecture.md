# System Architecture

## System Architecture

### Keel Farms Sales & Delivery Planning Assistant

### 1. Design Principles

Decisions are computed, not generated. Scoring uses classical ML; routing uses a constraint solver. Language models only phrase, summarize, and extract; they never choose a stop.

Every stop has a reason. The planner emits structured reason codes. Explanations are rendered from those codes and nothing else.

Deterministic by default. Fixed seeds, fixed solver time limits, versioned models and configuration. Same inputs, same plan.

Adapters at the edges. Every external system sits behind an interface, because the sponsor’s data delivery mechanism (Drive export → emailed Excel → API) will change during the project.

Small problem, simple system. ~170 accounts, 3 reps, 2–4 users. One Postgres database, one API process, one scheduler, one web app. No queues, no microservices.

No real data in the repo. Synthetic data is first-class; de-identification is a build step, not an afterthought.

### 2. System Context

### 3. Component Architecture

#### 3.1 Component responsibilities

### 4. Data Model

PostgreSQL 16 with PostGIS. Naming: snake_case, singular table names avoided in favor of plural for entities, *_id surrogate keys, created_at/updated_at on all mutable tables.

#### 4.1 Reference and master data

chains            (chain_id, name, blocked_weekdays int[], default_receiving_start time,
                   default_receiving_end time, demo_lead_days int)
accounts          (account_id, name, chain_id?, address, city, zip,
                   geom geography(Point), geocode_status, grade char(2)?,
                   account_type, assigned_rep_id?, active bool,
                   receiving_start time?, receiving_end time?,
                   pinned_interval_days int?, pinned_weekday int?,
                   service_minutes int?, first_sale_date date?, notes text)
account_aliases   (alias_id, account_id, source, external_key, external_name,
                   match_method, confidence numeric, reviewed bool)
reps              (rep_id, name, role enum(specialist, route), active,
                   home_geom geography(Point), work_start time, work_end time,
                   max_stops_per_day int?, vehicle_capacity_cases int?)
rep_agent_map     (rep_id, source, agent_code, valid_from date, valid_to date?)
skus              (sku_id, name, category enum(wine, cider_can, cider_keg),
                   pack_size, unit_price numeric, active)

#### 4.2 Fact data

import_batches    (batch_id, source, filename, file_hash, received_at,
                   status, row_count, error_count, imported_by)
visits            (visit_id, account_id, rep_id, visited_at timestamptz,
                   channel enum(in_person, phone), geom?, sold bool,
                   invoice_ref?, display_built bool, new_account bool,
                   new_pod bool, demo_requested bool, demo_pref_days text?,
                   demo_pref_hours text?, notes text, source_doc_no,
                   batch_id)
shelf_audits      (audit_id, visit_id, sku_id, present bool, facings int?,
                   placement enum(shelf, endcap, register_endcap, rack, other)?)
invoices          (invoice_id, account_id, rep_id?, invoiced_at date,
                   total numeric, source, source_ref, batch_id)
invoice_lines     (line_id, invoice_id, sku_id, qty numeric, unit_price, amount)
pods              (account_id, sku_id, first_seen date, last_seen date,
                   status enum(live, lost, recovered), placement?)
demos             (demo_id, account_id, scheduled_for date, submitted_at date?,
                   ambassador?, status, result_notes)

#### 4.3 Derived and planning data

features_account_daily  (account_id, as_of date, days_since_visit,
                         days_since_order, orders_90d, revenue_90d,
                         avg_order_value, visit_sale_rate_90d,
                         zero_sale_streak, live_pods, pods_lost_30d,
                         est_depletion_date, month, dow ...)   -- materialized view
kpi_rep_week            (rep_id, week_start, stops, in_person_stops,
                         zero_sale_stops, revenue, revenue_per_stop,
                         new_pods, new_accounts)                -- materialized view
account_scores          (account_id, as_of, model_version, p_sale numeric,
                         exp_rev numeric, option_value numeric,
                         recommended_interval_days int,
                         factors jsonb)   -- top contributors
travel_matrix           (from_id, to_id, seconds int, meters int, computed_at)
                         -- from_id/to_id are account_id or rep home
plans                   (plan_id, horizon_start date, horizon_days int,
                         status enum(draft, approved), model_version,
                         config_snapshot jsonb, solver_seed, created_by,
                         approved_by?, approved_at?, totals jsonb)
plan_stops              (stop_id, plan_id, rep_id, day date, seq int,
                         account_id, eta time, etd time, locked bool,
                         source enum(solver, manual), exp_value numeric,
                         reason_codes text[], explanation text?)
plan_exclusions         (plan_id, account_id, reason_codes text[])
overrides               (override_id, plan_id, user_id, at, action enum,
                         stop_id?, from_state jsonb, to_state jsonb, note?)

#### 4.4 Application data

users             (user_id, email, name, role enum(admin, director),
                   password_hash?, google_sub?, active)
settings          (key, value jsonb, updated_by, updated_at)
                   -- cost_per_mile, cost_per_hour, default_service_minutes,
                   -- zero_sale_streak_threshold, prospect_time_per_week ...
audit_log         (id, at, user_id, action, entity_type, entity_id, detail jsonb)
model_registry    (model_version, model_type, trained_at, train_range,
                   metrics jsonb, artifact_path, active bool)
prospects         (prospect_id, license_no, name, address, geom, license_type,
                   issued_on date, predicted_grade, predicted_grade_prob,
                   nearest_account_id, detour_seconds, status)   -- stretch

Entity resolution note. accounts is the canonical spine. Every source row references it through account_aliases. A source row whose alias is unresolved lands in raw_* with account_id = NULL and appears in the admin review queue; it is never silently dropped or silently merged.

### 5. Key Flows

#### 5.1 Nightly ingest and refresh

Idempotency: file_hash uniqueness on import_batches; natural-key upserts on (source, source_doc_no) for visits and (source, source_ref) for invoices.

#### 5.2 Plan generation

#### 5.3 Override and partial re-solve

Director edits (lock / move / remove / add) are written to overrides and applied to the draft. POST /plans/{id}/reoptimize re-runs stage 2 for affected rep-days only, treating locked stops as fixed, and re-runs stage 1 only if an account was added or removed. Reason codes are regenerated; manual stops receive manual_added.

#### 5.4 Backtest

For each week W in the evaluation window: build features as of W using only rows with visited_at/invoiced_at ≤ W, train or load the model excluding W+1, plan W+1, join to actual W+1 visits and invoices, compute metrics, write backtest_runs.

### 6. Scoring Design

#### 6.1 Targets

Data volume (thousands of visits, not millions) drives the choice: interpretable, low-variance models with well-understood calibration.

#### 6.2 Features

From features_account_daily: days since visit, days since order, orders and revenue trailing 30/90/365, visit-to-sale rate, zero-sale streak, live PODs, PODs lost recently, estimated depletion, grade (one-hot), chain, account type, rep, day of week, month, last placement type, demo in last 60 days. Seasonality features (snowbird flag by month, event proximity) are stretch.

#### 6.3 Expected value

EV(account, day) = P(sale) * E[rev | sale]
                 + w_pod   * P(pod_gap or pod_lost)
                 + w_place * P(display opportunity)
                 + w_overdue * overdue_days_normalized
Cost(account, day) = (travel_seconds/3600) * cost_per_hour
                 + (travel_meters/1609) * cost_per_mile
                 + (service_minutes/60) * cost_per_hour

Weights w_* are settings, initialized from sponsor input and tuned in backtest. The interval recommender picks the interval maximizing summed (EV − Cost) over a horizon.

#### 6.4 Explainability

Every score stores its top five contributing features with signed contributions (SHAP for tree models, standardized coefficients for linear). These populate factors and feed reason codes such as high_propensity.

### 7. Planner Design

#### 7.1 Stage 1 — assignment (which account, which rep, which day)

Decision variable x[a, r, d] ∈ {0,1}. Solved with OR-Tools CP-SAT.

Maximize Σ x[a,r,d] * (EV[a,d] − approx_cost[a,r,d])

Subject to: - Ownership: x[a,r,d] = 0 unless rep r owns a (or account is unowned/prospect). - Interval: accounts due in the horizon must be scheduled at least once; pinned weekday/interval respected. - Chain rules: no Publix on Wednesday (blocked_weekdays). - Rep-day capacity: Σ_a x[a,r,d] * service_minutes + approx_travel ≤ work_minutes; optional max_stops_per_day. - Vehicle capacity in cases where a delivery quantity is estimated. - Locks: x[a,r,d] = 1 for locked stops. - Geographic coherence: soft penalty on cluster spread per rep-day (k-means cluster labels precomputed).

approx_cost uses distance to the rep-day cluster centroid; exact travel comes from stage 2.

#### 7.2 Stage 2 — sequencing (in what order)

Per rep-day: single-vehicle VRPTW via OR-Tools routing library. Start and end at rep home base (or Plant City — confirm). Time windows from account or chain receiving hours; service times; fixed seed; time limit 5 s per rep-day. Output: sequence, ETA/ETD, travel totals.

If a rep-day proves infeasible (time windows), the planner drops the lowest-EV unlocked stop and records dropped_time_window in plan_exclusions.

#### 7.3 Determinism

Fixed random seeds; fixed time limits; solver parameters stored in plans.config_snapshot. CP-SAT with num_workers = 1 for reproducibility in the reference run (multi-worker permitted in interactive mode with results still deterministic given the same seed on the same build).

### 8. Reason Codes

Every included stop has ≥1 code; every due-but-excluded account has ≥1 code. This is a tested invariant.

### 9. Explanation Service and LLM Contract

Input to the model is a JSON object containing only: account display name, chain, grade, reason codes with their numeric parameters, and plan-level context (rep, day, sequence position). No raw notes, no addresses, no revenue history beyond what the codes carry.

System prompt constraints: use only supplied facts; one to two sentences; no recommendations beyond the codes; if a code is unknown, output its literal name. Responses are cached by SHA-256 of the input. A deterministic template fallback renders the same codes if the LLM is unavailable, so the product degrades gracefully to non-LLM text.

Plan Q&A (stretch) follows the same contract with the full plan JSON and the exclusion list as context.

### 10. API Surface

Base path /api/v1. All endpoints require a session; role noted where restricted.

POST   /auth/login                      POST /auth/logout      GET /auth/me

GET    /metrics/summary?from&to&rep&grade&chain&sku
GET    /metrics/trend?grain=week|month&...
GET    /metrics/reps?from&to
GET    /metrics/skus?from&to

GET    /accounts?flag=&grade=&rep=&chain=&q=
GET    /accounts/{id}                    GET /accounts/{id}/timeline
PATCH  /accounts/{id}                    -- pins, receiving windows, rep, service minutes
GET    /accounts/{id}/score

POST   /plans                            -- generate draft
GET    /plans                            GET /plans/{id}
POST   /plans/{id}/overrides             -- lock | move | remove | add
POST   /plans/{id}/reoptimize
POST   /plans/{id}/approve
GET    /plans/{id}/export?format=csv|pdf|ics&rep=
GET    /plans/{id}/explanations          -- lazy-rendered
POST   /plans/{id}/ask                   -- stretch

GET    /prospects?min_grade=&max_detour=  -- stretch
POST   /prospects/{id}/add-to-plan/{plan_id}

GET    /demos/requests                   GET /demos/recommendations -- stretch

GET    /admin/imports        POST /admin/imports (upload)      [admin]
GET    /admin/unmatched      POST /admin/unmatched/{id}/resolve [admin]
GET    /admin/settings       PUT  /admin/settings               [admin]
GET    /admin/reps           PUT  /admin/reps/{id}              [admin]
GET    /admin/chains         PUT  /admin/chains/{id}            [admin]
GET    /admin/users          POST /admin/users                  [admin]
GET    /admin/audit?from&to&user&action                         [admin]
POST   /admin/models/train   GET  /admin/models                 [admin]
POST   /admin/backtest       GET  /admin/backtest/{id}          [admin]

### 11. Security and Data Handling

Roles. director: dashboard, accounts, plans, overrides, exports. admin: everything plus users, settings, imports, models, audit. Enforced in API dependencies; the UI hides but never solely protects.

Sessions. HTTP-only secure cookies with signed session tokens; optional Google OAuth (sponsor uses Google Workspace). Password hashing with Argon2.

Audit. Every mutating action writes audit_log. Plan approvals are immutable.

Secrets. Environment variables only; .env.example committed, .env ignored.

Data separation. Real exports live only in the sponsor’s Drive and in the deployed database. The repo contains the synthetic generator and a deidentify.py script (hash account IDs, replace names with generated ones, jitter coordinates by ≤ 500 m, scale revenue by a hidden factor) used to produce demo and presentation datasets.

LLM boundary. Only reason codes, display names, and plan structure leave the system. No addresses, notes, or financial history are sent.

Recommendation to sponsor (FR-11.4): two roles today; SSO via Google Workspace; quarterly access review; separate service account for QuickBooks read access if granted; database backups nightly with 30-day retention.

### 12. Deployment

docker-compose.yml
  db        postgis/postgis:16
  osrm      osrm/osrm-backend (florida-latest.osm.pbf, prebuilt in CI)
  api       python:3.12 (FastAPI + core packages; runs scheduler in-process)
  web       node build → static, served by api or nginx

Local: docker compose up with synthetic data seeded on first run.

Production (pilot): single small VM or a PaaS (Fly.io / Render / Railway) with managed Postgres. OSRM can run on the same host; the Florida extract is small.

CI: GitHub Actions — lint, type-check, unit tests, integration test against a Postgres service container with synthetic data, build images. OSRM matrix build is cached as an artifact.

Performance envelope: travel matrix for 200 nodes is ~40k cells, computed once per geocode change. CP-SAT assignment for 200 × 3 × 10 ≈ 6,000 binaries solves in seconds. Sequencing 30 rep-days at 5 s each fits the 60 s budget with parallelism.

### 13. Technology Stack

### 14. Architecture Decision Records (summary)

| Component | Responsibility | Key interfaces |
| --- | --- | --- |
| Ingestion adapters | Parse each source into a canonical staging schema. One adapter per source and format: MobiSoftExcelAdapter, QuickBooksCsvAdapter, QuickBooksApiAdapter (later), RankingSheetAdapter, PodSheetAdapter, DemoSheetAdapter, DbprLicenseAdapter, AcsAdapter | DataSource.extract() -> Iterable[RawRecord]; writes to raw_* tables with import_batch_id |
| Entity resolution | Map MobiSoft customer codes, QuickBooks customer names, ranking sheet names, and license records to one account_id. Exact match → normalized match → fuzzy (token-set ratio + geographic proximity) → manual queue | resolve(batch) -> matches, unmatched; account_aliases table |
| Feature builder | Nightly SQL/Python job computing per-account, per-day features and KPI rollups into materialized views | features_account_daily, kpi_rep_week, kpi_account_week |
| Scoring service | Trains and serves P(sale), expected revenue given sale, reorder-date estimate, recommended interval, and option-value terms; produces top contributing factors | score(account_ids, horizon) -> ScoreTable |
| Planner | Stage 1 assigns accounts to rep-days; stage 2 sequences each rep-day with time windows. Honors locks and pins. Emits reason codes | plan(request: PlanRequest) -> Plan |
| Reason-code generator | Deterministic rules over scores, flags, constraints, and solver decisions; attaches codes to included stops and to excluded due accounts | explain(plan, scores, flags) -> Plan |
| Explanation service | Renders reason codes into sentences and summaries via LLM with a strict input contract; caches by hash of inputs | render(stop_reasons) -> str |
| Backtest harness | Replays historical weeks through scoring + planning with data frozen at week W; computes recall, projected vs actual zero-sale %, revenue/stop, distance | backtest(weeks) -> Report |
| Synthetic generator | Produces a full fake tenant: accounts with plausible Tampa-area geography, reps, 12 months of visits and invoices with grade-correlated behavior, POD churn, seasonality | generate(seed, n_accounts=170) |
| API | Auth, RBAC, endpoints for metrics, accounts, plans, overrides, exports, admin, imports; audit log | REST + JSON; OpenAPI |
| Web app | Dashboard, account views, plan builder with map and drag-to-move, admin | Talks only to API |
| Scheduler | Nightly: ingest drop folder → resolve → build features → refresh scores; weekly: retrain (optional) | APScheduler in-process or cron container |
| OSRM | Self-hosted routing on a Florida OSM extract; used to build the travel matrix | HTTP table and route endpoints |

| Model | Target | Type | Candidate algorithms |
| --- | --- | --- | --- |
| Sale propensity | sold on an in-person visit | Binary classification | Logistic regression (baseline), gradient boosting (LightGBM/sklearn HistGB) |
| Order value | Invoice total given sale | Regression, log-transformed | Ridge, gradient boosting |
| Depletion | Days until next order | Survival-style or regression from order cadence | Per-account cadence estimate with shrinkage toward chain/grade mean |
| Prospect grade (stretch) | A/B/C/D | Multiclass | Gradient boosting on non-customer features |

| Code | Attached to | Meaning |
| --- | --- | --- |
| interval_due | stop | Account is due under its recommended or pinned interval |
| overdue_{n}d | stop | Not visited for n days beyond interval |
| reorder_due | stop | Estimated depletion within horizon |
| high_propensity | stop | P(sale) in top quartile |
| high_value | stop | Expected revenue in top quartile |
| pod_lost | stop | Recent SKU loss detected; recovery visit |
| pod_gap | stop | Account carries fewer SKUs than peers of its grade/chain |
| display_opportunity | stop | Grade A/B with no display recorded |
| demo_requested | stop | Survey flagged a demo request |
| pinned | stop | Director pinned weekday or interval |
| locked / manual_added | stop | Director action |
| cluster_fit | stop | Included because it lies on the route with negligible detour |
| prospect | stop | Prospect inserted (stretch) |
| low_propensity | exclusion | P(sale) below threshold; not due |
| zero_sale_streak_{n} | exclusion | n consecutive zero-sale visits; recommend phone or on-demand |
| not_due | exclusion | Interval not reached |
| chain_blocked_day | exclusion | Blocked weekday for the chain |
| capacity | exclusion | Rep-day full; lower EV than included stops |
| dropped_time_window | exclusion | Infeasible with receiving windows |

| Layer | Choice | Rationale |
| --- | --- | --- |
| Language (backend) | Python 3.12 | OR-Tools, scikit-learn, pandas ecosystem |
| API | FastAPI + Pydantic | Typed contracts, OpenAPI for the frontend |
| DB | PostgreSQL 16 + PostGIS | Geospatial queries, materialized views, one store for everything |
| Migrations | Alembic |  |
| Optimization | Google OR-Tools (CP-SAT, routing) | Mature, free, deterministic with seeds |
| ML | scikit-learn, LightGBM, SHAP | Right size for the data |
| Routing engine | OSRM (self-hosted) | Free, fast, no API bill |
| Geocoding | US Census batch geocoder → Nominatim fallback | Free for US addresses |
| Scheduler | APScheduler | In-process, no extra service |
| Frontend | React 18 + TypeScript + Vite | Team familiarity; strong typing against OpenAPI |
| UI data | TanStack Query, Zod | Caching, validation |
| Charts | Recharts |  |
| Maps | MapLibre GL + free tile source | No Google Maps billing |
| PDF export | WeasyPrint or ReportLab | Server-side, template-driven |
| LLM | Anthropic API via server-side gateway | Reason-code rendering; swappable |
| Tests | pytest, Vitest, Playwright (smoke) |  |
| Packaging | Docker Compose; GitHub Actions |  |

| ADR | Decision | Alternatives | Why |
| --- | --- | --- | --- |
| 001 | Two-stage planner (CP-SAT assignment + VRPTW sequencing) | Single joint PVRPTW | Tractable, explainable, supports partial re-solve after overrides |
| 002 | Classical ML for scoring; LLM confined to explanation/extraction | LLM-as-planner (sponsor’s current approach) | Reproducibility, auditability, no hallucinated stops |
| 003 | Reason codes as the only input to explanations | Free-form LLM explanation from raw data | Prevents fabricated justifications; template fallback |
| 004 | File-first ingestion behind adapters; API later | Wait for API access | Sponsor’s delivery starts as Excel; avoids blocking |
| 005 | Canonical accounts spine with alias table and manual review queue | Trust one source’s IDs | Two systems with different keys and one year of overlap |
| 006 | Self-hosted OSRM + Census geocoder | Google Maps Platform | Cost, determinism, offline builds |
| 007 | Synthetic generator and de-identification as code | Ad-hoc test data | No-NDA constraint; parallel development from week 1 |
| 008 | Postgres materialized views for features/KPIs | Separate feature store | One database; refresh nightly is sufficient |
| 009 | Manager-only product; reps receive exports | Rep mobile app | Sponsor decision Sept 3; MobiSoft already serves reps |
| 010 | Python/FastAPI backend | ASP.NET Core | Modeling and optimization libraries are Python-native |
