# Keel Farms: AI Sales & Delivery Routing Assistant

USF CIS-4910 Senior Project, sponsored by Keel Farms Inc.

Prototype AI-assisted workflow tool that recommends daily sales/delivery
routing and staff assignments, and surfaces event/activation opportunities,
by combining internal business data (QuickBooks, Mobisoft CRM) with public
data sources.

See [docs/requirements.md](docs/requirements.md) for the sponsor's project
scope, [docs/architecture.md](docs/architecture.md) for the technical plan,
and [SECURITY.md](SECURITY.md) for secrets/data-handling practices.

To install it with real data, run it week to week and back it up, see
[docs/operations.md](docs/operations.md).

## Stack

- `backend/`: FastAPI (Python), PostgreSQL
- `frontend/`: React + TypeScript (Vite)

## Getting started

Install Python 3.13, Node 24 and Docker with Compose. The commands below
set up a local synthetic demonstration. For a sponsor database, follow
[the operating guide](docs/operations.md).

### Backend

From the repository root run `docker compose up -d db`. Then enter
`backend` and create the environment.

```sh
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

In a second terminal, enter `frontend`. Copy `.env.example` to `.env`
using the command for your platform above.

```sh
npm ci
npm run dev -- --host 127.0.0.1 --strictPort
```

Open http://127.0.0.1:5173. To check the production build run `npm run build`.

### Database

A local Postgres instance matching the default `DATABASE_URL` above is
provided via Docker:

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

To start over instead:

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
to a third-party AI API. It runs as its own Docker Compose service:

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

One-time setup (a few minutes, ~1-2GB disk):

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

## Team workflow

Branch protection requires a paid GitHub plan on private repos, so it isn't
enabled here. Please follow this convention manually instead: don't push
directly to `main`. Create a branch, open a PR, and get at least one
teammate's review before merging.

Scope items are tracked as [GitHub Issues](https://github.com/JacksonBopp/keel-farms/issues).
