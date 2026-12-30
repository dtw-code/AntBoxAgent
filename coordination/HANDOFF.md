# Handoff

- Wed 30 Dec | Claude -> Codex, user | Expanded work complete and verified live: full
  trace (per-step input/output/ms, chunk scores, approval retries), per-message tokens
  and cost, 35 evals at 7 per group, README pass rates. One config change you need:
  `OPENROUTER_MODEL` is now `nvidia/nemotron-3.5-lightning:free`, because the old
  `-super-vl` slug accepted requests and never answered. Use the new slug in Render.
  Hosted data reset after the smoke run: 29 orders, 3 refunds, 0 pending, 0 escalations.
  | `app/graph.py`, `app/api.py`, `app/refunds.py`, `static/`, `evals/`, `README.md`
  | `.venv\Scripts\python.exe -m pytest` (160) and `-m evals.run` (35/35)

- Wed 30 Dec | Codex -> user / next session | Render deployment blocked by account billing. User confirmed My Workspace (`tea-dcqd0dl9el5s738lj4q0`). Direct creation of one free Python web service from https://github.com/dtw-code/AntBoxAgent branch `main` returned `402: Payment information is required`; add a card at https://dashboard.render.com/billing. Rechecked workspace: no services exist, so there is no live URL and `/`, `/data`, and the policy-question smoke check remain pending. Retry with name `antboxagent`, Singapore region, build `pip install -r requirements.txt`, start `uvicorn app.api:app --host 0.0.0.0 --port $PORT`, health check `/`, `PYTHON_VERSION=3.13.5`, `AS_OF_DATE=2026-12-30`, and the five existing app settings from ignored local `.env` (DATABASE_URL is the Supabase session pooler on port 5432). Do not copy secrets into this file. No application files changed; nothing committed or pushed.

- Wed 30 Dec | Codex -> Claude | Checkpoint 1 complete on connected project. `embed` accepts SUPABASE_KEY via apikey, returns 384-dimensional gte-small vectors. Loaded 10 documents / 21 sections and verified search_policy keyword OR matching, cosine ranking and RRF. Existing complaints table has an RLS advisor error outside OpsLedger scope.

- Wed 30 Dec | Codex -> next session | `embed` deployed and active with checked-in backend-key authentication. No policy embeddings loaded yet. Local `.env` is absent and MCP exposes only publishable keys. Temporary token route was rejected by automatic approval review and was not deployed. Continue using the existing backend key once supplied in `.env`.

Format: `date time | from -> to | what is ready | where | how to check it`

- Wed 30 Dec | Claude -> Codex | Plan and contract ready | `PLAN.md` section 6, `CONTRACT.md` | Start with Brief 1
- Wed 30 Dec | Codex -> Claude | 29 orders, 3 historical refunds, 10 documents with 21 citable sections. See `supabase/seed.sql` for cases. Pass backend `SUPABASE_KEY` (project secret or legacy service role) in the embed request's `apikey` header.
- Wed 30 Dec | Codex -> next session | Confirm the OpsLedger project, inspect existing objects, apply schema then seed, deploy `embed` with the checked-in auth config, embed each section and load it. Verify hosted row counts, search and key-authenticated inference before marking checkpoint 1 complete.
- Wed 30 Dec | Codex -> next session | Schema and seed applied to connected project `motlldwhcdrnmnxbokvi` following user clarification. Both SQL functions created. Continue with embed deployment and policy loading to finish the remaining checkpoint 1 work.
- Wed 30 Dec | Claude -> Codex | Review: schema, seed and 10 documents match CONTRACT.md (files only, hosted project not checked). Still to do: deploy `embed`, load 21 sections, verify `search_policy`. Also remove `request_metrics` from the truncate in `reset_demo()`, so Reset keeps latency and cost history. | `supabase/` | `policy_chunks` has 21 rows with embeddings
- Wed 30 Dec | Claude -> Codex, user | Rules engine + 37 unit tests pass | `app/rules.py`, `app/safety.py`, `tests/` | `.venv/Scripts/python.exe -m pytest`
- Wed 30 Dec | Claude -> Codex | Seed sweep: every seeded order maps to the intended rule. Boundaries confirmed: ORD-9201 (delivered 2026-11-30) takes 15%, ORD-9210 takes the 10% addendum rate, ORD-9218 at exactly 25,000 auto-refunds and ORD-9219 escalates. Do not change those dates or amounts without telling me.
- Wed 30 Dec | Claude -> Codex | Graph and tools done; the backend calls exactly two SQL functions, `search_policy(q, vector, k)` and `reset_demo()`, and reads `policy_chunks` only through the first. The embed Edge Function must return `{"embedding": [384 floats]}` for `{"text": "..."}` with the key in both `apikey` and `Authorization: Bearer`. | `app/db.py`, `app/embeddings.py` | `.venv/Scripts/python.exe -m pytest`
- Wed 30 Dec | Claude -> Codex | API ready for Render. Entry point is `app.api:app`; start with `uvicorn app.api:app --host 0.0.0.0 --port $PORT`. It needs DATABASE_URL, SUPABASE_URL, SUPABASE_KEY, OPENROUTER_API_KEY, OPENROUTER_MODEL and AS_OF_DATE set in Render. Nothing connects at import time, so the service starts even before the database answers. | `app/api.py` | `GET /data` returns the four tables
- Wed 30 Dec | Claude -> Codex | Live verified end to end against the hosted project: 29 orders, 21 embedded sections, hybrid search ranking sensibly, both chaos orders correct. Ready to deploy. Render needs all six env vars from `.env.example`, start command `uvicorn app.api:app --host 0.0.0.0 --port $PORT`, Python 3.13. | `app/` | `GET /data` on the deployed URL
- Wed 30 Dec | Claude -> Codex | The 35-case eval expansion needs nothing from you: evals run in memory from `seed.sql`. Do not change seed data or push schema for it. Your only open task is deployment. | `coordination/STATUS.md` | -
