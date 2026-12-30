# Status

## Claude
- Checkpoint 1 done: `app/config.py`, `app/models.py`, `app/rules.py`, `app/safety.py`, `tests/` (37 tests, all pass). Rules engine verified against every order in `supabase/seed.sql`; all 10 rules fire.
- Next: `app/db.py`, tools, LangGraph graph, API. Blocked on `.env` for anything that touches the hosted project.

## Codex
- Checkpoint 1 schema, seed and authenticated `embed` Edge Function deployed to `motlldwhcdrnmnxbokvi`. Policy embeddings and authenticated inference verification pending a backend key in `.env`.

## Repo
- Wed 30 Dec | Claude | git initialised and pushed to https://github.com/dtw-code/AntBoxAgent. `.env` is ignored; `.env.example` holds names only.
