# Decisions

- One LangGraph graph, no multi-agent.
- Hybrid retrieval: full-text + pgvector (`gte-small`), merged by RRF.
- One policy section = one chunk.
- Business date fixed at 2026-12-30.
- Codex owns `supabase/`, `data/policies/`, GitHub and deployment. Claude owns `app/`, `static/`, `tests/`, `evals/`.
- No push to GitHub without the user's confirmation.
