# Running the system with real data

How to install the routing assistant on a machine Keel Farms controls, run it
week to week, back it up, and update it. For the public demonstration (synthetic
data only), see [deploy-demo.md](deploy-demo.md).

**The one rule:** real customer and sales data stays on a machine the team or
the sponsor controls. It never goes in the repository or on the public demo
(SRS S-N1.1). Keel Farms confirmed that its deployment runs locally on the
designated office computer without application sign-in. Bind the dashboard,
API, and supporting services to loopback (SRS S-N1.4).

## 1. Install

See [Getting started](../README.md#getting-started) for the macOS/Linux and Windows environment activation and copy commands.

You need Python 3.13, Node 24 (see `frontend/.node-version`) and PostgreSQL 16
(installed, or `docker compose up -d db` from the repository root).

```
cd backend
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # set the approved DATABASE_URL and LOCAL_ONLY=true
python -m alembic upgrade head    # creates every table at the latest schema
python -m uvicorn app.main:app --host 127.0.0.1 --no-proxy-headers --port 8000
```

```
cd frontend
npm ci
copy .env.example .env            # VITE_API_BASE_URL=http://localhost:8000
npm run build && npx vite preview --host 127.0.0.1 --port 5173 --strictPort
```

Open http://localhost:5173. If the browser opens http://127.0.0.1:5173, the
API also accepts that local origin with the current example configuration.
For an existing `backend/.env`, include both local origins in `CORS_ORIGINS`
and restart the backend to apply the change. The theme switch is beside
**Backend** in the header. The browser remembers your choice.

Local imports are enabled by default for a local database. Set
`ALLOW_DATA_IMPORTS=false` on the public demo. Do not forward any office
ports or add a reverse proxy. Verify the UI and API on the office computer,
then confirm both ports are unreachable from a second machine on the LAN.

**Optional services** (the app works without them):

- **Road distances:** an OSRM server at `OSRM_BASE_URL`. Without it, routes
  use straight-line miles. After preparing the road data, run
  `docker compose up -d osrm`.
- **Assistant tab:** Ollama at `OLLAMA_BASE_URL` with `llama3.2:3b`. It runs
  locally, so no customer data goes to an outside AI service.

Compose services started in Docker return after the Docker engine restarts
unless you explicitly stopped them. Use `docker compose ps` to check their
status. After a manual stop, run `docker compose up -d db osrm` if you use OSRM,
or `docker compose up -d db` for PostgreSQL alone.

## 2. Load the data

The first time, put the sponsor's exports in `backend/data/raw/` (never
committed) and run `python -m app.db.rebuild_local`. It imports the Mobisoft
visits, QuickBooks sales and the Florida license file in one step.

After that, use the app:

| How often | What | Where |
|---|---|---|
| Weekly | Mobisoft visit export | Imports tab: upload, check the preview, Import |
| Monthly | QuickBooks Sales by Customer Summary (Excel, one year per file) | Imports tab: upload, check the preview, Import |
| When it changes | The sponsor's route sheet | Data Sources tab |

## 3. The weekly routine

1. Import the week's Mobisoft export (above).
   The **Dashboard**'s **Overdue (N)** lists every account past its visit
   cadence, most overdue first, and the ones not visited yet. It counts to
   today, so it says when visits were last imported: accounts visited
   since then stay overdue until the next import.
   The Dashboard's cards (stops, revenue per stop against the $120 target,
   zero-sale rate against the 55% baseline, new PODs) cover the period
   picked -- the last 30-180 days of data, or custom dates -- and follow
   every filter.
2. **Routes** tab, next week: review the suggested route, Edit to move, lock,
   add or label stops, then **Approve**. **Not scheduled this week** lists
   every due account that isn't on a route and why: Over Capacity or
   delivery restrictions (add it by hand if it matters), outside the service
   area (add it anyway, or deactivate it), no map location, or an inactive
   rep. The list is saved with the plan; **Reset to suggested** rebuilds it.
   An Over Capacity account shows another rep with room nearby that week
   ("Suggested: Rep B · Tue · +6 mi"); while editing, **Add to Rep B (Tue)**
   puts it on that day. The account keeps its own rep; the stop shows
   "Covering for".
3. On each day, **Copy for rep** and send it by text or email. Reps tap the
   Google Maps link; they never log in.
4. Before planning, set who is working. Each rep's **Standard week** on the
   **Reps** tab is their usual days, hours and most stops in a day.
   **Use suggestion** fills it in from their check-ins. On the **Routes**
   tab, **Who's working this week** changes one week: a day off, an extra
   day, or different hours. The suggested route follows at once, and a
   saved plan follows on **Reset to suggested**. Anything left unset is
   estimated from check-ins and labelled "estimated". Each day starts at
   the rep's start time and must be back at Keel Farms by their end time.
   No day's loop from Keel Farms and back is over 160 miles
   (`max_day_loop_miles`). Each day's header shows when the rep is back and
   the round-trip miles; stops no day has time or miles for are listed as
   Over Capacity. Keep
   stores' delivery hours current on **Manage Accounts**. When a rep leaves,
   mark them as left on **Reps**, then give their accounts new reps on
   **Manage Accounts** (each is listed with a suggested rep). An account's
   rep can be changed there at any time; reset a week's plan to route it
   under the new rep.
5. After the next import, **How the week went** on the Routes tab shows each
   rep's visited and skipped stops; skipped ones lead next week's list.

## 4. Backups (S-N3.3)

```
python -m app.db.backup                         # writes backups/keel-farms-<time>.json.gz
python -m app.db.backup restore backups\FILE    # loads it into the database
```

A backup is every table plus its schema version, in one compressed file. It
keeps the newest 14. While it writes, the file is named `keel-farms-<random>.partial`
and becomes `keel-farms-<time>.json.gz` only once complete. A `.partial` file is
never a usable backup; one more than an hour old, left by an interrupted run, is
deleted by the next backup. Files named `tmp` followed by random letters were left by
interrupted runs of earlier versions; they are not backups and can be deleted.
Use an access-restricted folder for `BACKUP_DIR`, outside the
source directory. Gzip compresses the data. Use the office operating system's
file permissions and approved encrypted storage for backup copies. On Windows,
set the directory ACL to grant access only to the operator and authorized recovery
staff.

**Run it daily.** In Windows Task Scheduler, create a daily task that runs
`backend\.venv\Scripts\python.exe -m app.db.backup` with "Start in" set to the
`backend` folder. A daily backup means a failure loses at most a day. Anything
newer can be re-imported from that week's exports.

**To restore:** stop the backend, create a separate empty database, and set
`DATABASE_URL` to that destination before running the restore command. The
command upgrades the destination to the backup's schema and replaces its rows.
Compare counts and sample records before switching the application to it.
Practice this workflow using synthetic data before enabling the office schedule.

## 5. Updating the code

```
git pull
cd backend && pip install -r requirements.txt && python -m alembic upgrade head
cd ../frontend && npm ci && npm run build
```

Then restart the backend. `alembic upgrade head` changes the tables in place
and keeps the data. **Take a backup first.**

Before restarting, check that `backend/.env` contains `LOCAL_ONLY=true` and
lists both `http://localhost:5173` and `http://127.0.0.1:5173` in
`CORS_ORIGINS`. An `.env` copied before December 2026 has neither, and the
API then does not refuse requests from other computers. Restart it with the
loopback command from section 1.

A database made before migrations existed (Nov 2026) needs
`python -m alembic stamp 0001` once, then `upgrade head`.

## 6. Changing a business rule (S-N6.3)

Every business threshold lives in one of three files in
`backend/app/services/`. Edit the value there and restart the backend; nothing
else needs changing. `GET /api/policy` shows the values in force.

| File | Holds |
|---|---|
| `grading_policy.json` | Grade window and cutoffs, visit interval per grade (A 7, B 14, C 30 days), new-account period and intervals, Drop rule, watch margin |
| `routing_policy.json` | Service radius (80 mi), daily loop limit (160 mi), most extra miles for a cover suggestion (30), day start and default end (08:00, 17:00), average speed, minutes per stop, default rep week and stops per day, schedule look-back, prospect radius (50 mi) and the "near an A/B account" distance (5 mi) |
| `recommendation_policy.json` | $/stop target ($120), zero-sale baseline (55%), "well above target" multiple, status look-back, zero-sale share that flags review, minimum visits for on-demand, Rep Performance look-back |

## 7. When something looks wrong

| Symptom | Likely cause |
|---|---|
| Routes use straight-line miles | OSRM isn't running; routes still work |
| Assistant tab says it can't answer | Ollama isn't running; every other tab works |
| An import is refused as already imported | That exact file was imported before |
| A stop is flagged on the Routes tab | An edit put it on the store's closed day, past its hours, or on a rep's day off; move it or reset the week |
| "relation does not exist" errors | The schema is behind: `python -m alembic upgrade head` |
| An account is listed as "Rep inactive" | Its rep has left: assign a new rep on Manage Accounts, then reset the week |
| An account is listed as "No location" | Its address couldn't be placed on the map: on Manage Accounts (**Needs a location**) or from the Routes list, type the address and **Find on map**, or click the map to drop the pin, then save and reset the week. Imports keep a location set this way |
