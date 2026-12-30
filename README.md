# OpsLedger

A support agent for refund requests. It reads a customer message, finds the
relevant policy, applies the refund rules in code, and proposes an action that
a human approves before any money moves.

**Status:** in progress. Checkpoint 1 complete (schema, seed, policy documents,
rules engine). See [PLAN.md](PLAN.md) for the schedule.

## Design in one paragraph

One LangGraph graph, no multi-agent. The language model does two things only:
read intent from the message, and word the final answer. It never calculates an
amount, never decides eligibility, and never executes a refund. Every number
comes from [`app/rules.py`](app/rules.py), which is plain Python and fully
unit-tested. Policy retrieval is hybrid: Postgres full-text search and pgvector
embeddings merged by reciprocal rank fusion, so exact terms and reworded
questions both land.

## Safety

| Risk | How it is stopped |
|---|---|
| Model issues a refund | It cannot. Only `POST /actions/{id}/approve` executes one |
| Prompt injection in order notes | `customer_notes` never reaches the model; code flags it and says it was ignored |
| Double refund | Unique `idempotency_key` and unique `order_id` in `refunds` |
| "It's defective" as a fee waiver | Only `orders.defect_verified` waives anything |
| Runaway loops | No open-ended loop, a recursion limit, and retries stop at 3 |

## Layout

```
app/        rules engine, tools, graph, API
static/     single-page UI
tests/      unit tests
evals/      scenario evaluation
supabase/   schema, seed, embed Edge Function
data/       10 policy documents
```

## Running the tests

```
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pytest
```

## Configuration

Copy `.env.example` to `.env` and fill it in. `.env` is never committed.
The business date is pinned to `AS_OF_DATE=2026-12-30` so the demo and the
evaluation cases do not expire.
