# TheDataBreakdown

Turn a messy CSV or Excel file into data you can trust, then ask questions about it in plain English.

Every fix is a **proposal** you accept or reject. Nothing overwrites your original, and any decision can be undone later, even after you approved it.

![Demo](docs/demo.gif)

> **Status: foundation / rough demo.** The core loop works end to end and is tested (below). It is the base for a longer polish-and-testing effort, not a finished product. [What is not verified yet](#status-and-what-is-not-verified) is listed at the end.

## Run it

**On GitHub, nothing to install:** Code → Codespaces → Create codespace on `main`. The app starts by itself. Open the forwarded port **5173** and sign in as `demo@example.com` / `demo-password-123` (a throwaway local account with the sample file already uploaded; the seeding script refuses to talk to anything but localhost). The API docs are on port 8000 at `/api/docs`.

**Locally, no Docker** (Python 3.13, Node 22; SQLite and in-process jobs):

```bash
make setup     # Python and Node dependencies
make dev       # API on :8000, UI on :5173, demo account seeded
```

**Docker** (API, Celery worker, Redis, PostgreSQL, nginx):

```bash
cp .env.example .env          # fill in the four secrets (generation command is in the file)
docker compose -f infrastructure/docker-compose.yml --env-file .env up --build
# open http://localhost:8080
```

Try your own file, or `evaluation/data/sample_sales_messy.csv` (600 orders with 30 duplicates, mixed date formats, `$1,000.00`-style numbers, `NORTH`/`north`/`Nroth` spellings, outliers).

**Checks:** `make lint` · `make test` (backend and frontend) · `make e2e` (browser journey) · `make eval` (analyst vs an independent oracle) · `make bench` (messy-file benchmark). The same checks run in GitHub Actions on every push.

## The eight questions

### 1. What problem does this solve?

Real spreadsheets have missing values, duplicate rows, five date formats in one column, `"$1,200.50"` typed where a number belongs, and `North`/`north `/`Nroth` for the same region. Cleaning scripts fix these silently, so nobody can say afterwards what changed or why, and a wrong "fix" can't be taken back. Here the system reports what it found (*"15 duplicate records detected. 195 inconsistent date formats flagged…"*), proposes each correction with its reason and confidence, and keeps the decision, the original value and an audit trail. Then you can ask questions of the cleaned data and trust the numbers.

### 2. Why this architecture?

- **A ledger, not an overwrite.** The raw table is written once. Proposed fixes live in a `changes` table with a status. The cleaned table is *derived* as raw + accepted changes, so reverting is just flipping a status and rebuilding. This is what makes "reversible, even after approval" cheap and provable (the tests hash the raw table before and after).
- **FastAPI + Postgres + SQLAlchemy** because it is a recognisable, maintainable stack for client work. SQLite is the zero-setup fallback for development and tests, and the same test suite also runs on PostgreSQL.
- **Celery + Redis for uploads** so a large file never blocks the API. Modes are `inline` (tests), `thread` (dev) and `celery` (production).
- **The analyst can only see cleaned data**, through a separate read-only database identity (see 5).

Diagram: [`docs/architecture.png`](docs/architecture.png) · schema: [`docs/database_schema.png`](docs/database_schema.png) · details: [ARCHITECTURE.md](ARCHITECTURE.md).

### 3. What did you personally implement?

<!-- TODO(Tomas): rewrite this section in your own words, listing what *you* designed, wrote and decided. The list below is an inventory of what the repository contains, not a statement of who wrote which part. -->

What the repository contains:

- **Ingestion and validation:** CSV/XLSX only, with extension, size, magic-byte, zip-bomb and macro checks.
- **Profiling and detectors:** type inference, distributions, IQR outliers, exact and near duplicates, mixed and ambiguous date formats (DD/MM vs MM/DD resolved from column evidence), formatted and invalid numbers, spelling variants, missing values, a quality score.
- **The reversible ledger:** per-change accept/reject/undo, bulk decisions, per-row original-vs-cleaned view, decision history, audit export.
- **The analyst:** an in-house question parser, a plan validator, a SQL compiler and a read-only executor (see 4).
- **The application:** auth, per-user datasets, background jobs, structured logs, error format, rate limiting, saved reports and CSV export.
- **The interface:** React + TypeScript + Tailwind, Plotly charts.
- **Evaluation harness:** an independent pandas oracle, 62 gated questions, 26 held-out paraphrases, a benchmark.
- **Delivery:** Dockerfile, compose, Postgres role script, GitHub Actions.

### 4. How does the AI component work?

There is **no LLM and no external API**. The project brief asked for everything in-house, and for answers that are correct, consistent and refusable, which a deterministic pipeline can guarantee and a generative model cannot.

```
question ──► parse ──► validate ──► compile ──► execute (read-only) ──► explain + chart
              │
              ├─ Clarify: "Which date column?"  (asks, with options, instead of guessing)
              └─ Refuse:  forecast, causal, advice, mutation, raw SQL, other users' data
```

1. **Parse** maps the words onto this dataset's real columns, values and dates, and produces a structured `QueryPlan` (measure, aggregate, group-by, filters, time grain, period comparison, ranking). *Every* word has to be accounted for. A word that matches nothing is a refusal, never silently ignored, so a misread question cannot return a confident wrong number.
2. **Ambiguity** returns a clarification with choices (which date column, which measure, which filter column). The choice comes back as a hint and the same pipeline runs again.
3. **Refusals** carry a reason and suggest what *can* be asked.
4. **Validate** checks the plan against the schema. **Compile** turns it into one parameterised `SELECT` whose identifiers come only from the schema allow-list. User text never reaches SQL.
5. **Execute** on a read-only connection with a row cap and a timeout.
6. **Explain** is template-based and states the filters that were applied and how many values were excluded because they are still unresolved in the Cleaning tab.

**Consistency:** the same question always yields the same plan, the same SQL and the same result. Ties break alphabetically, and "last year" is relative to the dataset's latest date, not the wall clock.

**Measured** ([`evaluation/evaluation_report.md`](evaluation/evaluation_report.md)): 62/62 questions match an independent pandas oracle (shares no code with the analyst) and 62/62 are byte-identical across repeated runs. The same result holds on PostgreSQL. The 62 were written alongside the parser, so they overstate coverage. On **26 held-out paraphrases written once, run once: 21/26 (81%)**. The 5 misses are vocabulary gaps where it refuses or asks (`single`, `change from X to Y`, `spent`, `ignoring`, `cheapest`) and none returned a wrong number. They are the polishing backlog.

### 5. How do you prevent incorrect or unsafe operations?

Full list in [SECURITY.md](SECURITY.md). In short:

| Risk | Control |
|---|---|
| AI-generated SQL | None is generated. A plan is compiled to one parameterised `SELECT`; a guard rejects anything else; the database role can only `SELECT`. |
| Analyst reading other data | On PostgreSQL the `tdb_readonly` role has `SELECT` on the `analysis` schema only. It cannot see users, password hashes, raw uploads or the audit log (tested). On SQLite the analyst opens a separate file with `mode=ro`. |
| Malicious uploads | Extension allow-list, streamed size cap, magic-byte sniffing, xlsx zip-bomb and macro rejection, row/column caps, formulas never evaluated. |
| Cross-user access | Every dataset and report query is scoped to the owner; another user's id returns 404, not 403. |
| Credentials | scrypt password hashes, HS256 tokens with expiry, the server refuses to start in production without `TDB_SECRET_KEY`, secrets only from the environment. |
| Wrong cleaning | Nothing is applied until accepted; low-confidence and ambiguous cases are labelled; every transition is logged and undoable. |
| Wrong numbers | Unresolved values are excluded *and the answer says so*; a "Heads up" banner shows how much data the analyst is leaving out. |
| Spreadsheet formula injection | Exports escape cells that start with `=`, `+`, `-`, `@`. |

### 6. How did you test the application?

| Layer | What | Result |
|---|---|---|
| Backend | 87 pytest tests: processing, reversibility, API security and authorization, analyst, Celery worker | 86 pass + 1 skipped without Redis on SQLite; **87 pass on PostgreSQL 16 + Redis** |
| Reversibility | accept → revert → reject → accept again; raw-table hash unchanged; cleaned data equals raw + accepted | covered |
| Security | other user's dataset, injection strings, write attempts on the read-only connection, upload type/size/zip/macro cases, rate limit | covered |
| Analyst | 62-question gated evaluation against an independent oracle, 3 repeated runs, plus 26 held-out paraphrases | 62/62 correct and deterministic; 21/26 held-out |
| Cleaning accuracy | 600 generated orders with known injected defects; accept duplicate, date, number and category fixes only | **99.02%** of cells match the truth; 30/30 duplicates found at 100% precision |
| Frontend | 7 unit tests, strict TypeScript | pass |
| End to end | Playwright: sign up → upload → review → accept → undo → inspect row → ask → clarify → refuse → save report | pass |
| Production-shaped run | PostgreSQL roles from the init script, 2 uvicorn workers, a separate Celery worker, the SPA behind the production CSP in a real browser | clean, no console errors |

Testing found real bugs, including a grouped-median SQL error that only the evaluation caught, a CSV export that leaked an internal column, naive timestamps that would shift the audit trail for users outside UTC, engines that were never disposed and exhausted the database role's connections, and a sidebar that stayed on "Processing…".

**Messy-file benchmark** ([`evaluation/benchmark_batch1_report.md`](evaluation/benchmark_batch1_report.md)): 10 corrupted files (474 injected defects) reviewed by a blind accept/reject policy and scored cell by cell against clean originals: 99.565% before the general repairs, **99.804%** after (do-nothing 99.277%; 0 cells made worse; 306 of 474 defects fixed). The post-repair figure was tuned on the same batch, so it needs an unseen batch to mean much. What the corruption destroyed (blanks, sentinels, replaced keys) is flagged, never guessed.

### 7. What performance did you measure?

Single process, SQLite, this repo's generated data (`python -m evaluation.benchmark`, raw numbers in [`evaluation/benchmark_results.json`](evaluation/benchmark_results.json)):

| Rows | File | Ingest + profile | Accept all fixes | Rebuild cleaned table | Peak memory |
|---|---|---|---|---|---|
| 10,500 | 0.6 MB | 0.82 s | 0.09 s | 0.13 s | 131 MB |
| 52,500 | 3.3 MB | 4.3 s | 0.48 s | 0.60 s | 282 MB |
| 210,000 | 13.5 MB | 17.4 s | 2.04 s | 2.66 s | 841 MB |

Ingestion is linear at about 12,000 rows/s. Analyst queries at 210,000 rows (median): total 23 ms, by region 62 ms, top 5 95 ms, by month 80 ms, compare two periods 70 ms, grouped median 271 ms.

Not measured: PostgreSQL speed (correctness was verified there, not timing), concurrent users, and anything over 210,000 rows. Memory is about 4 KB per row, so the 500,000-row cap implies roughly 2 GB; that is the first scaling limit (see 8).

### 8. What would you improve with another month?

1. **Memory:** process in chunks or with Polars so the row cap stops being RAM-bound, and measure PostgreSQL under load.
2. **Analyst coverage:** close the 5 held-out gaps, then grow the held-out set from real client questions. Add growth/percent-change questions with explicit definitions instead of refusing them.
3. **Auth:** move the token from `sessionStorage` to an httpOnly cookie with CSRF protection; password reset and email verification; a shared (Redis) rate limiter, because the current one is per process.
4. **Ledger at scale:** a very dirty file proposes about 0.86 changes per row; add keyset pagination, per-column bulk review and saved decision rules ("always accept `NORTH` → `North`").
5. **Reports:** a dashboard layout with several charts and filters, scheduled exports.
6. **Delivery:** deploy to a cloud host, run the full CI on a real repository, add database migrations (Alembic) in place of `create_all`.

## Engineering decisions and tradeoffs

| Decision | Why | Cost |
|---|---|---|
| Rule-based analyst, no LLM | Correct, repeatable, testable, offline, no data leaves the server, no per-question cost. | Narrower vocabulary (81% on held-out phrasing); every new phrasing is code. An LLM could later be added *only* as another producer of the validated `QueryPlan`; this is not built. |
| Refuse or ask rather than approximate | A wrong confident number is worse than "I can't answer that". | More clarifying questions; some valid questions are refused today. |
| Cleaned table is derived, not edited | Reversal is trivial and provable. | A rebuild on read after decisions change (2.7 s at 210k rows). |
| Conservative fuzzy merging (ratio ≥ 0.86, rare vs ≥ 4× common) | A wrong merge silently corrupts data. | Typo variants like `Nroth` stay as their own category for the user to merge (the evaluation's 47 residual mismatches out of 4,800 cells are all in region and product). |
| Missing values, invalid entries and outliers are flagged, not auto-fixed, unless the table's own arithmetic proves the value | The system cannot know the right value; where `Revenue = Unit Price x Quantity` holds in the rest of the file it can, and says so. | Users decide; the analyst excludes them and says so. |
| Separate database identity for the analyst | Defence in depth: even a compiler bug cannot write or read app tables. | One more role and schema to provision (`init_readonly.sql`). |
| Pandas, not Polars, in this version | Fewer moving parts for a foundation. | Higher memory; see item 1 above. |
| In-memory rate limiter | No extra dependency for a first version. | Per process, so the effective limit is multiplied by the worker count. |
| Token in `sessionStorage` | Simple for a first version, no CSRF surface. | Readable by any script on the page. The CSP limits that; a cookie is the proper fix. |
| Plotly (basic bundle) | Interactive charts without writing a charting engine. | 1.3 MB JavaScript (439 KB gzipped); code-splitting is a quick win. |

## Status and what is not verified

- **Verified here:** the backend suite on SQLite and on PostgreSQL 16 with a real Redis and Celery worker, the evaluation on both databases, the browser journey, a production-shaped run without Docker, `docker compose config` with and without secrets.
- **Not verified:** `docker build` and `docker compose up` have **not** been run (the sandbox had no Docker daemon); the same pieces were exercised by hand, but the images themselves are untested. The GitHub Actions workflow has not run on GitHub (it parses, and every command in it was run locally). No cloud deployment has been done.
- **Sample data is synthetic.** The accuracy figures show the system recovers *injected* defects; they say nothing yet about a client's real files.

## Layout

```
backend/        api/ (routes, schemas) · services/ (datasets, analyst/, jobs) · processing/ (profiling, detectors, ledger) · models/ · tests/
frontend/       src/ (pages, tabs, components) · tests/e2e
evaluation/     benchmark_batch.py · reviewer.py · benchmark_batch1_report.md · questions.json · questions_heldout.json · expected_results.json · evaluation_report.md · oracle · benchmark · sample data
infrastructure/ Dockerfile · docker-compose.yml · nginx.conf · init_readonly.sql
docs/           architecture.png · database_schema.png · demo.gif
.github/workflows/ci.yml
```

[ARCHITECTURE.md](ARCHITECTURE.md) · [SECURITY.md](SECURITY.md) · [CONTRIBUTING.md](CONTRIBUTING.md)

## License

MIT. See [LICENSE](LICENSE).
