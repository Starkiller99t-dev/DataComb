# Security

Threat model: a signed-in user uploading untrusted files and typing untrusted text, on a server that also holds other users' data.

## Controls

| Concern | Control | Where |
|---|---|---|
| Authentication | scrypt password hashes; HS256 tokens with `exp` and `sub` required; constant-time login against a dummy hash so unknown emails are not distinguishable | `services/security.py` |
| Brute force | Per-client sliding window on register and login (429) | `api/ratelimit.py` |
| Authorization | Every dataset, change and report query is scoped to the owner. Another user's id returns **404**, so existence is not revealed | `api/deps.py`, `tests/test_api_security.py` |
| Upload type | Extension allow-list (`.csv`, `.xlsx`), then content sniffing: zip signature for xlsx; no NUL bytes and decodable text for CSV | `processing/ingest.py` |
| Upload size | Streamed cap (`TDB_MAX_UPLOAD_MB`), nginx `client_max_body_size`, row and column caps | `ingest.py`, `nginx.conf` |
| Zip bombs, macros | Declared unzipped size capped at 200 MB; `.xlsm` and workbooks with `vbaProject.bin` rejected; formulas are never evaluated | `ingest.py` |
| Code execution | Uploaded files are only ever parsed as data; nothing is executed, imported or `eval`ed | |
| AI-generated SQL | **None is generated.** The analyst compiles a validated plan into one parameterised `SELECT`. Identifiers come only from the dataset schema; user text only ever appears as a bound parameter; `assert_select_only` rejects multiple statements and write keywords as a second check | `services/analyst/compiler.py` |
| Read-only queries | PostgreSQL: role `tdb_readonly` has `SELECT` on schema `analysis` only, `default_transaction_read_only`, 5 s statement timeout, 20 connections. SQLite: separate file opened `mode=ro` with `query_only`, plus a progress-handler timeout | `infrastructure/init_readonly.sql`, `db.py` |
| Least privilege | Three identities: an admin (creates roles, never used by the app), `tdb_app` (non-superuser, owns the schemas), `tdb_readonly` (analyst) | `init_readonly.sql` |
| Credentials | Only from the environment; production refuses to start without `TDB_SECRET_KEY`; compose refuses to start with empty secrets; `.env` is git-ignored and docker-ignored | `config.py`, `docker-compose.yml` |
| Spreadsheet formula injection | Exported CSV cells starting with `=`, `+`, `-`, `@`, tab or CR are prefixed with `'` | `services/datasets.py` |
| Browser | CSP (`default-src 'self'`, no inline scripts, `frame-ancestors 'none'`), `nosniff`, `X-Frame-Options`, `Referrer-Policy`, `Cache-Control: no-store` on API responses, CORS allow-list | `nginx.conf`, `main.py` |
| Container | Non-root user; tests and dev tools not shipped; API port not published | `Dockerfile`, `docker-compose.yml` |
| Information leakage | Errors have a fixed shape and never include stack traces; the request id links a user report to a log line | `main.py` |

The analyst tests include writes and DDL attempted on the read-only connection, selects against app tables, injection strings in questions, and requests for other users' data.

## Known gaps (read before deploying for a client)

1. **Token storage.** The token lives in `sessionStorage` so it dies with the tab and there is no CSRF surface, but any script running on the page can read it. The CSP limits that. An httpOnly cookie with CSRF protection is the proper fix.
2. **Rate limiter is per process** and in memory. With 2 uvicorn workers the real limit is about twice the configured one, and it resets on restart. Use Redis or a gateway before exposing registration publicly.
3. **Client identity comes from `X-Forwarded-For`.** nginx overwrites it with the real peer address and the API port is not published, which is what makes `--forwarded-allow-ips "*"` safe. If you put another proxy or load balancer in front of nginx, configure nginx's `realip` module for it, or every user will share one bucket.
4. **No TLS in the compose file.** Terminate TLS in front of nginx (a load balancer or Caddy) and set `Secure` on any cookie you add.
5. **No email verification or password reset**, and no account lockout beyond the rate limit.
6. **No migrations framework.** Tables are created with `create_all`; schema changes need Alembic before there is real data.
7. **Docker images and the CI workflow have not been run** (see the README status section).
8. **Dependencies are pinned by range**, not by lock file. Add a lock and automated dependency updates.

## Reporting a vulnerability

Open a private security advisory on the repository, or email the maintainer. Please do not file a public issue for anything exploitable.
