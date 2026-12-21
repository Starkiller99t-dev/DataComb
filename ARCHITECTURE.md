# Architecture

![Architecture](docs/architecture.png)

## Components

| Part | Role | Code |
|---|---|---|
| Web (nginx) | Serves the built SPA, proxies `/api`, sets CSP and security headers | `infrastructure/nginx.conf` |
| API (FastAPI) | Auth, upload validation, ledger decisions, analyst, exports | `backend/main.py`, `backend/api/` |
| Worker (Celery) | Profiles an upload and proposes changes | `backend/celery_app.py`, `backend/services/jobs.py` |
| Redis | Job queue only (no data of value; a lost queue means re-uploading) | |
| PostgreSQL | App data in `public`; cleaned tables in `analysis` | `backend/db.py`, `infrastructure/init_readonly.sql` |
| SQLite | Dev/test fallback: app database plus a separate `analysis.db` | `backend/db.py` |

## Data flow

1. **Upload** (`POST /api/datasets`) is validated (type, size, content), stored under the data directory, and a `datasets` row is created with status `processing`. The API returns `202` and enqueues a job.
2. **Process** (worker): read the file as text, write it once to `raw_<id>`, profile every column, run the detectors, write one `changes` row per proposed fix (status `pending`), store the profile and quality report, set the dataset `ready`.
3. **Review** (`/changes`, `/changes/decide`): accept, reject or revert any change, singly or in bulk (by kind, column, group or confidence). Each transition writes a `change_events` row, and the dataset's cleaned table is marked stale.
4. **Clean** is derived lazily. The next read that needs it (`ensure_fresh`) rebuilds `analysis.clean_<id>` as *raw + accepted changes*, with typed columns.
5. **Ask** (`/ask`, `/query`): the question becomes a plan, then SQL, and runs on the read-only identity against the cleaned table only.

![Schema](docs/database_schema.png)

## The reversibility model

- `raw_<id>` is **written once and never updated**. A test hashes it before and after every decision.
- `changes` holds one proposal per row. `(dataset_id, row_id, column, action)` is unique. `status` is `pending`, `accepted` or `rejected`.
- `change_events` is **append-only**: `from_status → to_status`, actor, time. It is the audit trail, and `GET …/export/audit.csv` exports it.
- The cleaned table is a pure function of raw plus the accepted changes, so reverting a decision is `UPDATE status` plus a rebuild. There is no undo log to get out of sync.
- Changes the system cannot safely propose a value for (outliers, invalid numbers) carry no replacement and are *flagged only*, unless the table's own arithmetic or id sequence determines the right value (a `derived_value` proposal whose reason shows the formula). The analyst excludes unresolved values and the answer says how many.

Change kinds: `duplicate_row`, `missing_value`, `missing_token`, `date_format`, `invalid_date`, `number_format`, `invalid_number`, `implausible_value`, `category_variant`, `outlier`, `whitespace`, `unit_conversion`, `sign_error`, `sentinel`, `derived_value`, `inconsistent_value`, `key_conflict`, `invalid_boolean`.

## The analyst pipeline

`backend/services/analyst/`

| Step | File | Output |
|---|---|---|
| Parse | `parser.py` | `Ok(plan)`, `Clarify(slot, options)` or `Refuse(code, message, suggestions)` |
| Validate | `plan.py` | the plan checked against the dataset schema |
| Compile | `compiler.py` | one parameterised `SELECT`; identifiers from the schema allow-list only; `assert_select_only` as a second check |
| Execute | `executor.py` | read-only engine, row cap (1,000 rows), timeout (5 s); both are `Settings` fields, not environment variables yet |
| Explain | `explain.py` | template sentence, notes on exclusions, chart spec |

Design rules that keep answers correct:

- **Every token must be accounted for.** Leftover words refuse rather than get ignored.
- **Time is relative to the data**, not the clock: "last year" anchors on the latest date of the chosen date column.
- **Deterministic**: ties break alphabetically, no randomness, no model.
- A `QueryPlan` is plain JSON, which is what a saved report stores. Re-running a report re-runs the plan, not stored SQL.

## Background jobs

`TDB_JOBS_MODE`: `inline` (tests; runs in the request), `thread` (dev default), `celery` (production; Redis broker). The API and the worker share the database and the uploads volume and nothing else.

## API surface

| Area | Endpoints |
|---|---|
| Auth | `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me` |
| Datasets | `POST /api/datasets`, `GET /api/datasets`, `GET /api/datasets/{id}`, `DELETE /api/datasets/{id}`, `GET …/rows`, `GET …/rows/{row_id}` |
| Ledger | `GET …/changes`, `POST …/changes/decide`, `GET …/changes/{id}/history`, `GET …/export/clean.csv`, `GET …/export/audit.csv` |
| Analyst | `POST …/ask`, `POST …/query`, `POST …/query/export` |
| Reports | `POST/GET /api/datasets/{id}/reports`, `GET /api/reports/{id}/run`, `GET /api/reports/{id}/export.csv`, `DELETE /api/reports/{id}` |
| Health | `GET /api/health` |

Errors always have one shape: `{"error": {"code", "message", "request_id"}}`. Interactive docs are at `/api/docs` outside production.

## Configuration

All through environment variables (`backend/config.py`), validated at start-up.

| Variable | Default | Meaning |
|---|---|---|
| `TDB_ENV` | `development` | `production` requires `TDB_SECRET_KEY` and hides API docs |
| `TDB_SECRET_KEY` | none | Token signing key |
| `TDB_DATABASE_URL` | SQLite in the data dir | Use `postgresql+psycopg2://…` in production |
| `TDB_READONLY_DATABASE_URL` | none | Required with PostgreSQL: the analyst's role |
| `TDB_JOBS_MODE` / `TDB_CELERY_BROKER_URL` | `thread` / none | Background processing |
| `TDB_MAX_UPLOAD_MB`, `TDB_MAX_ROWS`, `TDB_MAX_COLUMNS` | 25, 500,000, 200 | Upload limits |
| `TDB_TOKEN_TTL_MINUTES` | 60 | Login lifetime |
| `TDB_ALLOW_REGISTRATION` | `true` | Turn off once accounts exist |
| `TDB_AUTH_RATE_LIMIT` | 20 per minute per client | Login/register throttle |
| `TDB_CORS_ORIGINS`, `TDB_LOG_LEVEL` | `http://localhost:5173`, `INFO` | |

## Logging

JSON lines with a request id (also returned as `X-Request-ID`): one `request` record per call with method, path, status and milliseconds, plus `processing enqueued`, decisions and errors. Passwords, tokens and file contents are never logged.
