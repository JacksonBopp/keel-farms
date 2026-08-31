# Keel Farms — AI Sales & Delivery Routing Assistant

USF CIS-4910 Senior Project, sponsored by Keel Farms Inc.

Prototype AI-assisted workflow tool that recommends daily sales/delivery
routing and staff assignments, and surfaces event/activation opportunities,
by combining internal business data (QuickBooks, Mobisoft CRM) with public
data sources.

See [docs/requirements.md](docs/requirements.md) for the sponsor's project
scope, [docs/architecture.md](docs/architecture.md) for the technical plan,
and [SECURITY.md](SECURITY.md) for secrets/data-handling practices.

## Stack

- `backend/` — FastAPI (Python), PostgreSQL
- `frontend/` — React + TypeScript (Vite)

## Getting started

### Backend

```
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload
```

API runs at http://localhost:8000, docs at http://localhost:8000/docs.

### Frontend

```
cd frontend
npm install
copy .env.example .env
npm run dev
```

Dashboard runs at http://localhost:5173.

### Database

A local Postgres instance matching the default `DATABASE_URL` above is
provided via Docker:

```
docker compose up -d
```

## Team workflow

Branch protection requires a paid GitHub plan on private repos, so it isn't
enabled here. Please follow this convention manually instead: don't push
directly to `main` — create a branch, open a PR, and get at least one
teammate's review before merging.

Scope items are tracked as [GitHub Issues](https://github.com/JacksonBopp/keel-farms/issues).
