# Security Notes

This project will eventually touch real Keel Farms business data (QuickBooks
financials, Mobisoft CRM customer data). These are the baseline practices for
the team.

## Secrets

- Never commit real credentials, API keys, or `.env` files. Only `.env.example`
  files (with blank/placeholder values) belong in the repo.
- `backend/.env` and `frontend/.env` are gitignored. Copy from the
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

  If it flags a real credential, remove it from the release and notify the
  credential owner so they can revoke or rotate it. Preserve Git history.

## Automated scanning

- **Dependabot** is enabled on this repo for `backend` (pip), `frontend`
  (npm), and GitHub Actions. It opens PRs for known-vulnerable dependencies.
- GitHub's secret scanning (server-side) requires GitHub Advanced Security,
  which isn't available on a free private repo. The pre-commit hook above is
  the substitute until/unless that changes.

## Data handling

- Don't commit real customer, sales, or financial data/exports into the repo,
  even as sample/test fixtures. Use synthetic/fake data for local development
  and tests.
- Keel Farms confirmed that the real-data app runs on a designated office
  computer, without application sign-in or roles. Bind all services to
  loopback, set `LOCAL_ONLY=true`, and disable Uvicorn proxy headers. Do
  not place a LAN or internet proxy in front of the office app.
- The browser can reach the local API from `http://localhost:5173` and
  `http://127.0.0.1:5173` using the example configuration. CORS is a browser
  policy. The loopback bind and API peer/Host checks enforce local access.
- The hosted demonstration uses synthetic records exclusively. Disable
  imports on its public API and keep the sponsor database and backups on
  approved local storage. See [the operating guide](docs/operations.md).
