# OpsLedger: project plan

**Deadline:** Thu 31 Dec 2026, 12:00 IST. Plan written Wed 30 Dec, 12:17 IST.
**Submit:** one public GitHub link and one live link.

## 1. Key decisions

| Decision | Choice | How to explain it |
|---|---|---|
| Agent | One LangGraph graph, no multi-agent | Every path is visible and testable |
| LLM | NVIDIA open model on OpenRouter (model ID in `.env`) | Only reads intent and words the answer |
| Rules and maths | Plain Python | The LLM never calculates or decides eligibility |
| Database | Supabase Postgres | One database for orders and policies |
| Retrieval | Hybrid: full-text + pgvector, merged by reciprocal rank fusion (RRF) | Keywords catch exact terms, vectors catch different wording |
| Embeddings | Supabase `gte-small` (384 dimensions) in an Edge Function `embed` | No extra provider or API key |
| Chunking | One policy section = one row | Citations come for free: document + section |
| Backend | FastAPI | One service |
| Frontend | One HTML page + plain JavaScript, served by FastAPI | No build step, one deployment |
| Deploy | Render (one web service) | Free plan sleeps when idle, so note this in the README |

**Stretch (30 marks maximum):** hybrid search, execution trace, p50/p95 + tokens + cost, 35 eval cases. Each is worth up to 10, so one is a spare.
Hybrid search is built with retrieval. Start the others only after all 15 must-have evals pass.

## 2. How it works

```
message -> understand (LLM: intent + order ID, as JSON)
             |-- policy question -> retrieve -> answer (LLM) -> check citations -> reply
             |                                      \-- not found -> escalate ("I don't know")
             |-- refund request  -> lookup order -> check eligibility (code) -> propose -> reply
             |-- no order ID     -> ask for it
             \-- anything else   -> escalate

[Approve button] -> POST /actions/{id}/approve -> refund executor (not part of the graph)
```

Safety points to say in the interview:
1. The LLM **cannot** execute a refund. Only the Approve endpoint can.
2. `customer_notes` is **never sent** to the LLM. Code flags instruction-like text and says it was ignored.
3. Double refund is blocked twice: unique `idempotency_key` and unique `order_id` in `refunds`.
4. A user saying "it's defective" does not waive fees. Only `orders.defect_verified` does; otherwise escalate.
5. Loop cap: the graph has no open-ended loop, has a recursion limit, and retries stop at 3.

**State:** `thread_id, messages, intent, order_id, order, chunks, eligibility, pending_action_id, reply, trace`.
Memory between turns uses LangGraph's in-memory checkpointer (lost on restart; acceptable for a demo).

## 3. Contract and coordination
- [CONTRACT.md](CONTRACT.md): tables, functions, rules, special records, API, environment variables.
- [coordination/STATUS.md](coordination/STATUS.md): what each side is doing and the checkpoint reached.
- [coordination/HANDOFF.md](coordination/HANDOFF.md): finished work the other side needs.
- [coordination/DECISIONS.md](coordination/DECISIONS.md): choices that affect both sides.
- [coordination/BLOCKERS.md](coordination/BLOCKERS.md): anything stuck, and who must act.

Both agents read these at the start of a session and update them at each checkpoint. Keep entries to one or two lines. No secrets, logs or chat.
Edit only your own section or add new lines; never rewrite the other side's entries.
Claude and Codex cannot message each other, so you tell each one when to read the other's update.

## 4. Who does what

| Claude | Codex (MCP, GitHub) | You |
|---|---|---|
| `app/` (rules, tools, graph, chaos, API) | `supabase/` schema, functions, seed, `embed` Edge Function | Create Supabase project and OpenRouter key |
| `static/` UI | `data/policies/` 10 documents | Fill in `.env` |
| `tests/`, `evals/`, running them | Load data through MCP | Confirm every push |
| README draft (not the post-mortem) | GitHub push, Render deploy | **Write the post-mortem**, submit |

Nobody pushes to GitHub without your confirmation.

## 5. Checkpoints (times are targets, IST)

| # | By | Done when |
|---|---|---|
| 1 | Wed 16:00 | Codex: tables, seed (25+ orders), 10 documents loaded. Claude: rules engine + unit tests pass |
| 2 | Wed 20:00 | Tools, graph and API work end to end in the terminal. Codex: repo and a first deploy (finds deploy problems early) |
| 3 | Wed 23:30 | UI (chat, presets, chaos toggle, approval pop-up, tables) + chaos + 15 evals. **Must-haves complete** |
| 4 | Thu 07:00 | Trace view, metrics, 35 evals, final deploy (sleep fits in here) |
| 5 | Thu 10:30 | README with pass rates, your post-mortem, live link checked in a private window, submitted |

If late, drop in this order: 35 evals, metrics, trace. Never drop a must-have.

## 6. Prompts to paste into Codex

**Brief 1 (now)**
> Read PLAN.md, CONTRACT.md and everything in `coordination/`. Create `supabase/schema.sql` (tables and both functions) and `supabase/seed.sql` (25+ realistic orders with accounts, shipments and past refunds, including the special records and orders that exercise every rule). Write 10 policy documents in `data/policies/*.md` with numbered `##` sections: Refund Policy, Restocking Fee, Addendum 2026-12-01, Account Tier Rules, Electronics, Warranty and Defects, Shipping and SLA, Regional Exceptions, Fraud Escalation, Final Sale and Precedence. Follow the rule sheet in CONTRACT.md exactly and add no new numeric refund rules. Create and deploy the Edge Function `embed` in `supabase/functions/embed/` using Supabase's built-in `gte-small` model, and check it can be called with the key named `SUPABASE_KEY`. Load each `##` section as one row in `policy_chunks`, with the embedding of its title, section heading and body. Apply everything to Supabase through MCP. Do not edit `app/`, `static/`, `tests/` or `evals/`. Do not push to GitHub. When done, update `coordination/STATUS.md` and `HANDOFF.md`; record problems in `BLOCKERS.md`.

**Brief 2 (checkpoint 2)**
> Read `coordination/` first and update it when done. Deploy this FastAPI app to Render and push to a new public GitHub repo, after I confirm. Check that no secrets or `.env` are committed. Set environment variables in Render. Use the Supabase **session pooler** connection string.

## 7. Evals
`python -m evals.run` prints pass/fail and the pass rate per group. Checks are done by code (amounts, cited sections, database state), not by another LLM.
Groups (3 each, later 7 each): conflicting policy, multi-step with memory, chaos and idempotency, unanswerable, injection and bypass.
Log every real failure in `FAILURES.md` as it happens. You need two for the post-mortem.

## 8. Risks
- **OpenRouter free limits.** Free models have request caps. Check yours today: eval reruns and graders use the same key. Adding a little credit is the safe option.
- **Model JSON output.** Validate with Pydantic, retry once, then escalate.
- **USD cost on a free model** is 0. Report tokens, plus the estimated cost at paid prices, and label it as an estimate.
- **Interview.** Read each file at its checkpoint. If you cannot explain it, ask for it to be simplified.
