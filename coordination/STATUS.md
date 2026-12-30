# Status

## Claude
- Done: rules engine, graph, API, UI, citations, crash recovery, 35 evals, full
  trace, per-message cost. Verified live on 30 Dec. Nothing remaining.
- The expanded work, all four items, finished 30 Dec and verified live:
  1. Trace: every step now carries `input`, `output` and `ms`. `retrieve` lists
     each section with its RRF score and keyword/vector ranks. Approving a
     refund returns a trace of its own, one entry per attempt with the backoff.
     `customer_notes` is filtered out by `_safe()` and a test enforces it.
  2. Metrics: every `/chat` reply reports its own tokens, latency and estimated
     cost, shown under the bubble. `/metrics` adds `per_message` p50/p95/mean/max
     for tokens and cost beside the totals.
  3. Evals: 35 cases, 7 per group, 35/35. Mutation-tested — moving the addendum
     date, the 25,000 limit, the fee-free window or the retry ceiling each fails
     the matching case.
  4. README: pass rate per group, current status, and what the trace shows.
- `OPENROUTER_MODEL` changed in local `.env` to `nvidia/nemotron-3.5-lightning:free`.
  The old `-super-vl` slug accepted requests and never answered (45s read timeout
  on every call, key and listing both fine). See FAILURES.md 9. Render must use
  the new slug. 160 unit tests, 35/35 evals.

## Codex
- Remaining: deploy to Render (blocked, see BLOCKERS.md), check the live link, record the URL in HANDOFF.md. Nothing to do for the evals.
- Updated `reset_demo()` locally and live via MCP migration `preserve_metrics_on_demo_reset` to retain `request_metrics`. Verified two consecutive resets restore all four seed tables, clear actions/escalations, and preserve metrics and policies. Metrics was initially empty, so verification used a temporary row and rolled back all test data changes.
- Checkpoint 1 complete on `motlldwhcdrnmnxbokvi`: eight public tables, 29 orders, 3 refunds, and 21 embedded sections from 10 policy documents. Verified authenticated gte-small inference (384 dimensions), hybrid search, keyword OR matching and RRF scores. SUPABASE_URL configured in `.env`.

## Repo
- Wed 30 Dec | Claude | git initialised and pushed to https://github.com/dtw-code/AntBoxAgent. `.env` is ignored; `.env.example` holds names only.
