# Keel Farms: AI Sales & Delivery Routing Assistant

USF CIS-4910 Senior Project, Fall 2026, sponsored by Keel Farms Inc.
Team: Rameesha Rajmohamed, Malik Mais, Jackson Bopp, Md Reefat Jalil.

Keel Farms' three field reps cover about 470 store accounts, which they
planned by hand; about 55% of recorded visits made no sale. This tool reads
the company's MobiSoft CRM and QuickBooks exports, grades every account by
its sales, works out which ones are due, and plans each rep's week of routes
in seconds (under 13 s locally even at double the real data volume, against a
60 s target). A manager reviews and edits the plan,
approves it, and prints a route sheet for each rep. Everything runs on one
office computer: the database, the confidential sales records and the AI
Assistant's processing stay on it, and no account data is sent to a
third-party AI API. A few features do contact outside services: looking up a
store's location sends its address to OpenStreetMap Nominatim and, if
Nominatim can't place it, to the US Census geocoder (as a last resort, the
store's name and city go to Nominatim). The maps load OpenStreetMap tiles for
the area on screen. Opening a route or prospect link in Google Maps sends the
stops' coordinates, or the prospect's name and address, to Google, and a
prospect's **Phone & website** link sends its name and city to Google Search.

**Live demo:** [keel-farms.vercel.app](https://keel-farms.vercel.app), with
synthetic data only. Imports are turned off and the Assistant is hidden. The
API sleeps when idle, so the first load can take up to a minute.

## What it does

| Tab | What the manager does there |
|---|---|
| **Accounts / Manage Accounts** | See each account's A-D grade, sales per stop and when it is due; pin a grade, change a visit interval, fix a location |
| **Imports / Data Sources** | Upload MobiSoft, QuickBooks and route-sheet exports; review anything that didn't match before it is saved |
| **Reps** | Set each rep's working days, hours and accounts |
| **Routes** | Generate the week's plan, then lock, move, add or remove stops, re-optimize, approve, export CSV and print route sheets |
| **Prospects / Map** | Browse prospect stores ranked by potential and distance; see accounts and prospects on a map |
| **Performance** | Sales per stop and zero-sale rate against the $120-per-stop target |
| **Activations** | Suggest where to hold sampling events: clusters of strong-selling accounts close together |
| **Assistant** | Ask plain-language questions about the figures on screen (read-only, local model) |

**How routes are planned.** Each rep's week is a vehicle routing problem with
time windows (NP-hard), so the planner uses a fast heuristic rather than an
exact solver: a *sweep* splits the due stops into days by compass direction
from the farm, then *nearest neighbor* orders each day by road miles. Hard
limits: no day over 160 miles round trip, nothing beyond 80 miles, and each
store's receiving hours and blocked days. Anything left out is listed with a
reason. See [backend/app/services/routing.py](backend/app/services/routing.py).

**What the Assistant does not do.** It can't change plans, grades or data;
the backend computes every number and the model only describes them. Imported
text is cleaned and fenced as data before it reaches the prompt, so
instructions hidden in a store name are not followed. Each reply is checked
before it is shown: one that copies the model's instructions or carries the
prompt's own labels is replaced with a safe message. Its answers can still be
wrong: in a live review of 20 answers, 13 were fully supported by the data.

## Stack

- `backend/`: FastAPI (Python 3.13), SQLAlchemy, PostgreSQL, Alembic migrations
- `frontend/`: React + TypeScript (Vite), Leaflet maps
- **Routing:** self-hosted [OSRM](https://project-osrm.org) for road miles,
  falling back to straight-line distance
- **Assistant:** [Ollama](https://ollama.com) running Llama 3.2 3B locally
- PostgreSQL, OSRM and Ollama run in Docker Compose, bound to `127.0.0.1`
  only. The FastAPI backend and React frontend are started separately with
  the commands under [Getting started](#getting-started), also on
  `127.0.0.1`. A real-data install keeps every one of them reachable from
  that computer only.

## Documentation

- [docs/requirements.md](docs/requirements.md): the sponsor's scope and discovery findings
- [docs/architecture.md](docs/architecture.md): architecture and design decisions
- [docs/operations.md](docs/operations.md): installing with real data, the weekly routine, backups
- [SECURITY.md](SECURITY.md): secrets and data handling
- The final SRS (v4.0: requirements and test plan) and Detailed Design
  Document (v3.0) are course deliverables submitted separately.

## Testing

```
cd backend && pytest -q --cov        # backend tests with coverage
cd frontend && npm test              # frontend tests
```

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs on every push
and pull request: backend tests (coverage must stay at or above 70%), ruff,
pip-audit, frontend lint, tests, build and `npm audit`, and a detect-secrets
scan. On December 6, 2026, [CI run 47692222272](https://github.com/JacksonBopp/keel-farms/actions/runs/47692222272)
on `main` at
[`bee5781`](https://github.com/JacksonBopp/keel-farms/commit/bee57814a5e411b829abfd6b001e1e8fe0257773)
passed 827 backend and 284 frontend tests (1,111 in total), with backend
line coverage of 92.49%.

These are automated results. Formal acceptance against the SRS v4.0 test
plan covers 88 test cases: 73 passed, 5 passed with a deviation, 3 partly
passed, 2 failed (including Assistant grounding, 13 of 20) and 5 have not
been run yet (including the first-time user trial and the one-month uptime
check). Details are in the SRS.

Security tests include SQL-injection strings through every free-text field
and URL id, direct and indirect prompt injection against the Assistant, and
checks that every Docker port is bound to this computer only.

## Getting started

```sh
git clone https://github.com/JacksonBopp/keel-farms.git
cd keel-farms
```

Install Python 3.13, Node 24 and Docker with Compose. The commands below
set up a local synthetic demonstration. For a sponsor database, follow
[the operating guide](docs/operations.md).

### Backend

From the repository root, start the database, enter `backend` and create
the environment. Run the rest of this section from `backend/`.

```sh
docker compose up -d db
cd backend
python -m venv .venv
```

On macOS or Linux, run `source .venv/bin/activate` and
`cp .env.example .env`. On Windows PowerShell, run
`.venv\Scripts\Activate.ps1` and `Copy-Item .env.example .env`. Use an
existing `.env` only after verifying it points to a disposable demo database.

```sh
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m app.db.seed
python -m uvicorn app.main:app --host 127.0.0.1 --no-proxy-headers --port 8000
```

The seed command drops and recreates the connected tables with 170 synthetic
accounts, 3 reps and their sample history. Run it only on the demo database.
Use `python -m alembic upgrade head` to upgrade a real database after taking
a backup.

The API is at http://127.0.0.1:8000 and its docs are at
http://127.0.0.1:8000/docs.

### Frontend

In a second terminal, go from the repository root into `frontend`
(`cd frontend`) and run the rest of this section there. Copy `.env.example`
to `.env` using the command for your platform above.

```sh
npm ci
npm run dev -- --host 127.0.0.1 --strictPort
```

Open http://127.0.0.1:5173. To check the production build run `npm run build`.

### Database

A local Postgres instance matching the default `DATABASE_URL` above is
provided via Docker (run from the repository root):

```
docker compose up -d
```

**Schema changes are Alembic migrations** (`backend/alembic/`), so a database
holding real plans and manager settings is upgraded in place instead of
rebuilt:

- **Bring a database up to date:** `python -m alembic upgrade head` (from
  `backend/`). A new real-data database starts this way too.
- **Changing a model:** after editing `app/db/models.py`, run
  `python -m alembic revision --autogenerate -m "what changed"`, read the
  generated file in `alembic/versions/`, and commit it with the model change.
  `tests/test_migrations.py` fails if the models and migrations disagree.
- **A database made before migrations existed** (built by `create_all`):
  run `python -m alembic stamp 0001` once, then `upgrade head`.

To start over instead (from `backend/`):

- **Synthetic data:** `python -m app.db.seed` drops and recreates the tables
  (and marks them as current, so a later upgrade only runs newer migrations).
- **Real data** (only if you have the raw exports in `backend/data/raw/`,
  which are never committed):

  ```
  python -m app.db.rebuild_local
  ```

  This drops the tables and re-runs the Mobisoft, QuickBooks, and prospect
  imports in one step. It keeps what lives only in the database: manager
  overrides (visit interval, weekday, pinned grade), the reps, and each
  account's grade history. Route plans are not kept (regenerate them from
  the Routes tab). It refuses to run against anything but a local database.

  Rep names never live in the code (S-N1.1). The first import names agent
  codes from `backend/data/raw/sponsor/known_reps.json` if you have it
  (`{"0001": {"name": "...", "role": "sales_upsell", "is_active": true}}`);
  otherwise each code is "Agent 0001" until you name it on the Reps screen.

### Checking release data isolation

From `backend/`, point `DATABASE_URL` at the verified local sponsor reference
database and run both checks before delivery:

```
python -m app.db.privacy_check
python -m app.db.privacy_check --archive PATH_TO_RELEASE_ZIP --where
```

The first checks tracked files. The second scans the proposed source ZIP.
Customer-specific findings require corroborating fields in the same record.
Credential signatures and private export, backup, or key files are also
checked. Output contains counts and optional redacted file locations.
An unavailable reference database or an unreadable package is inconclusive.
Review bundled media separately and verify that the public demo serves its
synthetic seed. Keep verification evidence local.

Keel Farms runs the real-data install on its office computer without an
application sign-in. The hosted demonstration shows synthetic data, with
imports disabled.

### Manual route-sheet updates

If QuickBooks or Mobisoft API access is unavailable, export the workbook's
`ABCD` sheet as CSV. In the dashboard, open **Data Sources**, add or select a
**CSV Upload** source, and use its **Choose file** button. The uploader detects
whether the file is a prospect list or a route sheet. Route sheets are always
previewed first: the manager sees the proposed additions, updates, and review
items, then explicitly approves the import. Prospect CSVs retain their normal
refresh behavior.

The same import is available from the backend when needed:

```powershell
cd backend
python -m app.db.import_route_snapshot "C:\path\to\2026 Route Optimization.xlsx - ABCD.csv"
```

This updates confidently matched account addresses and exact rep
assignments. Accounts that are not found are created when their row has a
usable name; ambiguous matches and rep assignments are written to an
adjacent `.import-review.csv` for review. Each row's grade, action, sales,
and suggested frequency are kept as a dated route snapshot -- history shown
next to the app's own grade, which always comes from the account's visits.
No dated visits or sales are invented from the sheet's totals.

Before importing, the command checks the column layout and requires explicit
manager approval. If columns are renamed, added, duplicated, or missing, it
stops before changing the database and writes an adjacent `.format-review.txt`.
After reviewing the proposed changes, approve the route sheet explicitly:

```powershell
python -m app.db.import_route_snapshot "C:\path\to\route-export.csv" --approve
```

Use `--check` to inspect a file without importing it.

### Local LLM (Assistant tab)

The dashboard's "Assistant" tab generates plain-language summaries using a
**local** model via [Ollama](https://ollama.com) -- no account data is sent
to a third-party AI API. It runs as its own Docker Compose service (start it
from the repository root):

```
docker compose up -d                                  # starts Postgres + Ollama
docker exec -it keel-farms-ollama-1 ollama pull llama3.2:3b   # one-time model download
```

(Container name may differ slightly; run `docker ps` to confirm if the pull
command fails.) If the Assistant tab shows a "not reachable" error, this
step hasn't been done yet, or Ollama isn't running.

### Real driving distances (Routes tab)

Route ordering uses real driving distance via a self-hosted
[OSRM](https://project-osrm.org) instance -- no coordinates sent to a
third-party mapping API. **Optional**: if you skip this, routing
automatically falls back to straight-line distance, so nothing breaks;
you just get a less precise route order. The Routes tab then says the miles
and stop order are straight-line (S-N3.1), and so does the CSV export; a plan
made that way keeps saying so until it is re-optimized with OSRM running.

One-time setup, from the repository root (a few minutes). The prepared
Florida road data takes about 3.6 GB in `osrm-data/`, including the roughly
660 MB OpenStreetMap download that the script keeps. Preparation needs more
free disk space and memory than that while it runs, so leave headroom.

```
./scripts/prepare_osrm_data.sh
docker compose up -d osrm
```

### Printed route sheets (Routes tab)

Once a week's plan is approved, **Print route sheets** (next to Export CSV)
opens a print preview: one US Letter page per rep per day, plus a week
overview page per rep when printing the whole week. Each day's **Print**
button (next to Copy for rep) opens it on just that rep and day. Pick reps,
days and options in the bar, then **Print / Save as PDF** opens the
browser's print window, where you choose a printer or "Save as PDF".

Each day sheet shows the stops in driving order with planned arrival,
street address, receiving hours, why the stop is due, a Done box and room
for notes, plus a sketch of the day's loop and a QR code that opens the
route in Google Maps. Problems that are the manager's to fix (a day running
past the rep's end time, over 160 mi) are listed in the preview, not
printed. Page breaks are worked out in `frontend/src/routeSheets.ts` from
the sheet's type sizes in `index.css`; change the two together.

## Known limitations and future work

- The route heuristic is fast and explainable but not optimal: with the same
  stops fixed to each day, its stop order was a median 4.82% longer than the
  exact best over 11 sample days. An exact or metaheuristic solver (e.g.
  Google OR-Tools) is the first improvement to try.
- The Assistant's answers are not always grounded in the data (13 of 20 fully
  supported in a live review), so it only explains and never decides.
- No field savings (miles, hours, revenue) have been measured yet.
- The Assistant uses a small local model so that the figures it is shown
  stay on the office computer. For better answers it can be replaced with a
  modern paid model, such as an enterprise plan from a major AI provider whose terms keep
  business data out of model training. Any Ollama model is one setting
  (`OLLAMA_MODEL` in `backend/.env`); a hosted API needs a small change to
  `backend/app/services/chat.py`. The figures the Assistant is shown would
  then leave the computer, so this is the sponsor's decision.
- No sign-in: the tool is meant for one office computer, and every port is
  bound to that computer only. A hosted or multi-user version needs a login first.
- Activation suggestions use internal sales data only; foot traffic, local
  events and weather need a confirmed data source.

## Team workflow

The repository is public, and branch protection is not enabled on `main`.
Please follow this convention instead: don't push directly to `main`. Create
a feature branch, open a PR, let CI pass, and get at least one teammate's
review before merging.

Scope items are tracked as [GitHub Issues](https://github.com/JacksonBopp/keel-farms/issues).
