# Keel Farms: AI Sales & Delivery Routing Assistant

USF CIS-4910 Senior Project, sponsored by Keel Farms Inc.

Prototype AI-assisted workflow tool that recommends daily sales/delivery
routing and staff assignments, and surfaces event/activation opportunities,
by combining internal business data (QuickBooks, Mobisoft CRM) with public
data sources.

See [docs/requirements.md](docs/requirements.md) for the sponsor's project
scope, [docs/architecture.md](docs/architecture.md) for the technical plan,
and [SECURITY.md](SECURITY.md) for secrets/data-handling practices.

## Stack

- `backend/`: FastAPI (Python), PostgreSQL
- `frontend/`: React + TypeScript (Vite)

## Getting started

### Backend

```
cd backend
python -m venv .venv
.venv\Scripts\activate        # MacOS: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env        # MacOS: cp .env.example .env
docker compose up -d db       # starts local Postgres (run from repo root)
alembic upgrade head          # creates the schema
python -m app.db.seed         # generates synthetic sample data
uvicorn app.main:app --reload
```

API runs at http://localhost:8000, docs at http://localhost:8000/docs.

`app.db.seed` generates realistic **synthetic** sample data shaped like the
real business (170 accounts within ~50mi of Plant City FL, 3 reps, seasonal
patterns) -- it is not real Keel Farms data. See
[docs/requirements.md](docs/requirements.md#discovery-findings-kickoff-meeting-2026-09-03)
for why we're developing against synthetic data.

### Frontend

```
cd frontend
npm install
copy .env.example .env       # MacOS: cp .env.example .env
npm run dev
```

Node version is pinned in `frontend/.node-version`; `fnm`/`nvm` pick it up on
`cd frontend`, and CI reads the same file.

Dashboard runs at http://localhost:5173.

### Database

A local Postgres instance matching the default `DATABASE_URL` above is
provided via Docker:

```
docker compose up -d db
```

**Schema is owned by Alembic migrations, not by the models directly.** Anything
that changes `app/db/models.py` needs a matching migration in the same change,
or `tests/test_migrations.py` fails.

```
alembic upgrade head                              # apply migrations
alembic revision --autogenerate -m "what changed" # after editing models.py
alembic current                                   # which revision am I on
alembic downgrade -1                              # step back one
```

`app.db.seed` only manages **rows**; it will refuse to run against a database
that has no schema and tell you to migrate first.

**Upgrading a database created before Alembic was introduced.** Developer
databases built by the old `create_all` already contain these tables, so
`alembic upgrade head` would fail on them. Record them as already-baselined:

```
alembic stamp 0001
```

Migration tests run against SQLite so CI needs no database service. That covers
table and column drift, but not dialect-specific behaviour — **verify
migrations against the real Postgres container before merging** anything that
touches enums, constraints, or indexes.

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
you just get a less precise route order.

One-time setup (a few minutes, ~1-2GB disk):

```
./scripts/prepare_osrm_data.sh
docker compose up -d osrm
```

## Team workflow

Branch protection requires a paid GitHub plan on private repos, so it isn't
enabled here. Please follow this convention manually instead: don't push
directly to `main`. Create a branch, open a PR, and get at least one
teammate's review before merging.

Scope items are tracked as [GitHub Issues](https://github.com/JacksonBopp/keel-farms/issues).
