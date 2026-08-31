# Security Notes

This project will eventually touch real Keel Farms business data (QuickBooks
financials, Mobisoft CRM customer data). These are the baseline practices for
the team.

## Secrets

- Never commit real credentials, API keys, or `.env` files. Only `.env.example`
  files (with blank/placeholder values) belong in the repo.
- `backend/.env` and `frontend/.env` are gitignored — copy from the
  `.env.example` in each folder and fill in real values locally.
- A pre-commit hook ([detect-secrets](https://github.com/Yelp/detect-secrets))
  scans staged changes for likely secrets before they can be committed. Set
  it up once per clone:

  ```
  cd backend
  pip install -r requirements-dev.txt
  cd ..
  pre-commit install
  ```

  If it ever flags something real, remove the secret from the file (and from
  git history if it was already committed) — don't just approve past it.

## Automated scanning

- **Dependabot** is enabled on this repo for `backend` (pip), `frontend`
  (npm), and GitHub Actions — it opens PRs for known-vulnerable dependencies.
- GitHub's secret scanning (server-side) requires GitHub Advanced Security,
  which isn't available on a free private repo — the pre-commit hook above is
  the substitute until/unless that changes.

## Data handling

- Don't commit real customer, sales, or financial data/exports into the repo,
  even as sample/test fixtures. Use synthetic/fake data for local development
  and tests.
- The prototype dashboard has no authentication yet (see `backend/app/main.py`).
  Before pointing it at real Keel Farms data, add login/access control —
  don't deploy it open on the internet in the meantime.
- CORS in `backend/app/core/config.py` is currently locked to
  `http://localhost:5173`. Update it deliberately for any deployed
  environment rather than opening it to `*`.

## Open items to raise with Keel Farms during discovery

- Any compliance requirements around customer or financial data.
- Who should have access to the dashboard once real data is connected.
- Where the prototype should be hosted (their infra vs. ours) for the
  semester.
