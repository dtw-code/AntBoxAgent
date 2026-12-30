# Status

## Claude
- Checkpoint 1 done: `app/config.py`, `app/models.py`, `app/rules.py`, `app/safety.py`, `tests/` (37 tests, all pass). Rules engine verified against every order in `supabase/seed.sql`; all 10 rules fire.
- Checkpoint 2 (part): `app/backend.py`, `app/db.py`, `app/embeddings.py`, `app/llm.py`, `app/tools.py`, `app/refunds.py`, `app/graph.py`. 74 tests pass with fakes, no network.
- Checkpoint 2 done in code: `app/api.py` and `app/container.py`. All six contract endpoints exist, 94 tests pass with fakes.
- Checkpoint 3 (part): `static/` UI done — chat with verdict badges and a collapsible trace, 15 presets, chaos toggle, approval dialog, four tables and a metrics strip. Checked in a browser against fakes; both chaos orders behave correctly.
- Checkpoint 3 done: `evals/` with 15 cases, 5 groups, 15/15 offline. 96 unit tests pass. One real bug found by the evals and logged in `FAILURES.md`.
- Live run done against project `motlldwhcdrnmnxbokvi`: database, `embed`, `search_policy`, OpenRouter and all six endpoints work end to end. Chaos orders behave; refunds, escalations and metrics are written.
- Two real bugs found live and fixed: the proposal breakdown did not add up on screen, and a policy question took 46s. Both in `FAILURES.md`.
- UI now has New chat (fresh thread, ledger untouched) beside Reset demo. Verified live in a browser: new thread forgets, old thread remembers, reset restores.
- Two more fixes from using it by hand: an unclear message naming an order now asks instead of escalating, and the ledger no longer shows stale rows for a moment after a reset.
- `request_metrics` truncated so p50/p95 will reflect the fixed latency. It is empty now and fills on first use.
- OpenRouter free daily allowance is exhausted (`limit_remaining: 0`). Resets at 00:00 UTC, which is 05:30 IST. Adding credit is the safe option before the demo.
- Next: Render deploy, then the 35-case expansion. 113 unit tests, 15/15 evals.

## Codex
- Updated `reset_demo()` locally and live via MCP migration `preserve_metrics_on_demo_reset` to retain `request_metrics`. Verified two consecutive resets restore all four seed tables, clear actions/escalations, and preserve metrics and policies. Metrics was initially empty, so verification used a temporary row and rolled back all test data changes.
- Checkpoint 1 complete on `motlldwhcdrnmnxbokvi`: eight public tables, 29 orders, 3 refunds, and 21 embedded sections from 10 policy documents. Verified authenticated gte-small inference (384 dimensions), hybrid search, keyword OR matching and RRF scores. SUPABASE_URL configured in `.env`.

## Repo
- Wed 30 Dec | Claude | git initialised and pushed to https://github.com/dtw-code/AntBoxAgent. `.env` is ignored; `.env.example` holds names only.
