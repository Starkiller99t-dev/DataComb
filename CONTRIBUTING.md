# Contributing

## Set up

```bash
make setup     # Python and Node dependencies
make dev       # API on :8000 and UI on :5173 (it proxies /api), with a demo account
```

Or open the repository in a GitHub Codespace: the same thing starts automatically.

## Before you open a pull request

```bash
ruff check backend evaluation frontend/tests scripts   # lint
pytest backend/tests                             # backend, SQLite
cd frontend && npm test && npm run build         # types, unit tests, build
python -m evaluation.run_evaluation              # analyst must stay 62/62 and deterministic
make bench                                       # messy-file benchmark: >= 99.8% and no correct cell made wrong
pytest frontend/tests/e2e                        # browser journey (needs the build above)
```

CI runs the same, plus the backend suite on PostgreSQL and Redis. To reproduce that locally, set `TDB_TEST_PG_ADMIN_URL`, `TDB_TEST_PG_URL`, `TDB_TEST_PG_RO_URL` and `TDB_TEST_REDIS_URL` (see the top of `backend/tests/conftest.py` for example values). The database must be empty and disposable: the fixture drops and recreates its schemas for every test.

## Rules that protect the product

- **Raw data is never updated.** Anything that changes cleaned data goes through a `changes` row and its status. If you add a detector, its proposals must be reversible and must carry a reason and a confidence.
- **The analyst never builds SQL from text.** New question types extend the parser and `QueryPlan`; the compiler only emits parameterised `SELECT`s over schema-allowed identifiers.
- **Refuse or ask; never guess.** A wrong confident number is worse than a clarification. A leftover word in a question is a refusal.
- **Same question, same answer.** No randomness, no wall-clock dependence, explicit tie-breaks.
- **Timestamps are timezone-aware UTC.** Use `UtcDateTime` columns.

## Adding to the analyst

1. Add the question to `evaluation/questions.json` with its category. For an answer, the expected value comes from the independent pandas oracle in `evaluation/oracle.py` (do not reuse analyst code there).
2. Implement it in `parser.py` / `plan.py` / `compiler.py`.
3. Run the evaluation. New phrasings you did **not** tune against belong in `questions_heldout.json` and are reported, not gated.

## Style

Python: ruff (config in `pyproject.toml`). TypeScript: strict mode. UI copy: sentence case, plain verbs, say what happened and what to do next; errors never apologise.

## Commits and pull requests

Small, focused commits; say *why* in the message. A pull request that changes behaviour includes a test that fails without it.
