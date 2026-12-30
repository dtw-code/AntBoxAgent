# Status

## Claude
- Checkpoint 1 done: `app/config.py`, `app/models.py`, `app/rules.py`, `app/safety.py`, `tests/` (37 tests, all pass). Rules engine verified against every order in `supabase/seed.sql`; all 10 rules fire.
- Checkpoint 2 (part): `app/backend.py`, `app/db.py`, `app/embeddings.py`, `app/llm.py`, `app/tools.py`, `app/refunds.py`, `app/graph.py`. 74 tests pass with fakes, no network.
- Next: API endpoints, then the UI, chaos toggle and evals. Nothing has been run against the hosted project yet; waiting on `.env`.

## Codex
- Checkpoint 1 complete on `motlldwhcdrnmnxbokvi`: eight public tables, 29 orders, 3 refunds, and 21 embedded sections from 10 policy documents. Verified authenticated gte-small inference (384 dimensions), hybrid search, keyword OR matching and RRF scores. SUPABASE_URL configured in `.env`.

## Repo
- Wed 30 Dec | Claude | git initialised and pushed to https://github.com/dtw-code/AntBoxAgent. `.env` is ignored; `.env.example` holds names only.
