# Status

## Claude
- Checkpoint 1 done: `app/config.py`, `app/models.py`, `app/rules.py`, `app/safety.py`, `tests/` (37 tests, all pass). Rules engine verified against every order in `supabase/seed.sql`; all 10 rules fire.
- Checkpoint 2 (part): `app/backend.py`, `app/db.py`, `app/embeddings.py`, `app/llm.py`, `app/tools.py`, `app/refunds.py`, `app/graph.py`. 74 tests pass with fakes, no network.
- Checkpoint 2 done in code: `app/api.py` and `app/container.py`. All six contract endpoints exist, 94 tests pass with fakes.
- Checkpoint 3 (part): `static/` UI done — chat with verdict badges and a collapsible trace, 15 presets, chaos toggle, approval dialog, four tables and a metrics strip. Checked in a browser against fakes; both chaos orders behave correctly.
- Next: the evals. Nothing has been run against the hosted project yet; waiting on DATABASE_URL and the OpenRouter values.

## Codex
- Updated `reset_demo()` locally and live via MCP migration `preserve_metrics_on_demo_reset` to retain `request_metrics`. Verified two consecutive resets restore all four seed tables, clear actions/escalations, and preserve metrics and policies. Metrics was initially empty, so verification used a temporary row and rolled back all test data changes.
- Checkpoint 1 complete on `motlldwhcdrnmnxbokvi`: eight public tables, 29 orders, 3 refunds, and 21 embedded sections from 10 policy documents. Verified authenticated gte-small inference (384 dimensions), hybrid search, keyword OR matching and RRF scores. SUPABASE_URL configured in `.env`.

## Repo
- Wed 30 Dec | Claude | git initialised and pushed to https://github.com/dtw-code/AntBoxAgent. `.env` is ignored; `.env.example` holds names only.
