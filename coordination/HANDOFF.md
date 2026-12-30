# Handoff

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
