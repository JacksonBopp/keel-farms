# Temporary demo hosting (not the real deployment)

This is for sharing a working preview with the sponsor -- a quick, free,
throwaway public link. It is **not** the project's real architecture and
isn't meant to be kept running long-term:

- No self-hosted OSRM (real driving distance) or Ollama (AI assistant) --
  both need more than a free hosting tier can run (gigabytes of map data /
  a local LLM, kept warm). The app already degrades gracefully without
  them: routing falls back to straight-line distance automatically, and
  the frontend hides the Assistant tab entirely when built with
  `VITE_DEMO_MODE=true` (see `frontend/src/App.tsx`) rather than showing
  it broken.
- Uses the same synthetic seed data as local dev -- never real Keel Farms
  records (see requirements.md's discovery findings for why).
- Free tiers spin down when idle. The first request after a quiet period
  can take 30-60 seconds to wake the backend back up -- expected, not a
  bug. Fine for "here's a link, take a look before our call," not for an
  always-on production tool. When `VITE_DEMO_MODE=true`, the frontend
  already handles this: it retries the health check for about a minute
  and shows "Waking up the demo server..." instead of a dead page or a
  raw connection error in every tab (see `frontend/src/App.tsx`).

When there's real budget/production intent, revisit
`docs/architecture.md`'s self-hosted OSRM/Ollama sections instead of
trying to stretch this setup further.

## Backend + database: Render (free tier)

1. Create a free account at render.com and connect the GitHub repo.
2. **New + -> PostgreSQL.** Free plan, any region/name (e.g.
   `keel-farms-demo-db`). Wait for it to finish provisioning, then open it
   and copy the "External Database URL" -- it looks like
   `postgresql://user:pass@host/dbname`. <!-- pragma: allowlist secret -->
3. **New + -> Web Service**, pointed at this repo:
   - Root directory: `backend`
   - Runtime: Python 3
   - Build command: `pip install -r requirements.txt`
   - Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - Plan: Free
4. Add environment variables on the web service:
   - `ALLOW_DATA_IMPORTS=false` keeps uploads disabled on the public demo.
   - `DATABASE_URL` -- the connection string from step 2, but with
     `postgresql+psycopg://` instead of `postgresql://` at the start
     (SQLAlchemy needs the driver name; Render's string doesn't include
     it).
   - `CORS_ORIGINS` -- `["https://YOUR-VERCEL-URL.vercel.app"]` (a JSON
     array, quotes and brackets included -- `cors_origins` is a list
     field). You won't know the exact Vercel URL until after the Vercel
     step below; come back and fill this in, then trigger a redeploy.
5. Once it deploys, open the service's **Shell** tab (or run one-off jobs
   via Render's dashboard) and run:
   ```
   python -m app.db.seed
   ```
   This creates the tables and loads the same synthetic dataset used
   locally. Only needs to run once.
6. Confirm it's up: `https://YOUR-RENDER-URL.onrender.com/api/health`
   should return `{"status":"ok"}` (allow for the cold-start delay on the
   first request).

## Frontend: Vercel (free tier)

1. Create a free account at vercel.com, "Add New -> Project," import the
   same repo.
2. Set the project's root directory to `frontend`. Vercel auto-detects
   Vite (build command `npm run build` / output `dist`) -- no
   `vercel.json` needed for this app (single-page, no client-side
   routing to configure rewrites for).
3. Environment variables:
   - `VITE_API_BASE_URL` -- `https://YOUR-RENDER-URL.onrender.com` (from
     the backend step above, no trailing slash).
   - `VITE_DEMO_MODE` -- `true` (hides the Assistant tab for this build
     only -- see the note in `frontend/src/App.tsx`).
4. Deploy. Once it's live, copy the Vercel URL back into the backend's
   `CORS_ORIGINS` env var (step 4 above) and let Render redeploy, or the
   frontend's requests will be blocked by CORS.

## Sending the link

See the sponsor-update email draft from this session for wording that
makes clear the data is synthetic and the link is a temporary preview,
not the final production system.
