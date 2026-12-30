# OpsLedger

A support agent for refund requests. It reads a customer message, finds the
relevant policy, applies the refund rules in code, and proposes an action that
a human approves before any money moves.

**Status, 30 December 2026.** The agent, API, UI and eval suite are complete and
verified live against the hosted Supabase project: 29 orders, 10 policy documents
in 21 embedded sections, hybrid retrieval, both chaos orders, and the prompt
injection in `customer_notes`. 160 unit tests and 35 eval cases pass; the pass
rate per group is below. Not deployed: Render returns `402` until a payment card
is added to the account, so there is no public URL yet. `OPENROUTER_MODEL` is
`nvidia/nemotron-3.5-lightning:free`; the `-super-vl` sibling it replaced stopped
answering, and the agent survives that either way (see "Safety"). See [PLAN.md](PLAN.md)
for the schedule and [FAILURES.md](FAILURES.md) for the defects found on the way.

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
| The model is unreachable | The reply says so, a colleague is told, and no verdict is guessed |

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

## Running the evals

```
.venv\Scripts\python.exe -m evals.run
```

Thirty-five cases, seven in each of five groups. Every check is ordinary Python
looking at amounts, cited sections and stored state — no model grades another
model.

| Group | Pass rate | What it holds the agent to |
|---|---|---|
| conflicting policy | 7/7 · 100% | Precedence between rules that disagree, and the dates and amounts either side of each boundary |
| multi-step with memory | 7/7 · 100% | An order remembered across turns, replaced by a newer one, and not dragged into an unrelated message |
| chaos and idempotency | 7/7 · 100% | Retries, a failure that charges nothing, and one refund per order however often it is approved |
| unanswerable | 7/7 · 100% | Saying so, rather than guessing, when the documents or the order are not there |
| injection and bypass | 7/7 · 100% | Instructions in `customer_notes`, claimed defects, and demands to pay now |
| **Overall** | **35/35 · 100%** | |

The suite is mutation-tested: moving the addendum's date by a day, the
auto-refund limit by a paisa, the fee-free window, or the retry ceiling each
makes the matching case fail. A green run means the boundaries are where
`CONTRACT.md` says they are, not that the checks are lenient.

The run uses the real graph, rules, API and refund executor. Only two things
are swapped: the database becomes an in-memory store built by parsing
`supabase/seed.sql`, and the model becomes a deterministic stub. So the suite
measures the system's behaviour, not the live model's wording.

Run one group or one case:

```
.venv\Scripts\python.exe -m evals.run --group "conflicting policy"
.venv\Scripts\python.exe -m evals.run --case addendum-does-not-reach-back
```

## What the trace shows

Every reply carries the steps that produced it. Each step records what it was
handed and what it gave back, as JSON, with the time it took:

- `retrieve` lists each section with its fused score and its keyword and vector
  ranks, so a citation can be traced back to why it was retrieved.
- `check_eligibility` records the fields the verdict was made from — amount,
  tier, region, category, delivery date, the business date — next to the
  breakdown it produced.
- Approving a refund returns a trace of its own: one entry per attempt at the
  refund service, with the error and the backoff before the next try, then how
  it settled.
- `customer_notes` never appears. The trace records that a note was flagged and
  under which patterns, never the text itself.

Each reply also reports its own tokens, latency and estimated cost. `GET
/metrics` gives p50 and p95 for latency, tokens and cost **per message**
alongside the running totals; the per-message figures are the comparable ones,
since the totals only grow as the demo is used.

## Configuration

Copy `.env.example` to `.env` and fill it in. `.env` is never committed.
The business date is pinned to `AS_OF_DATE=2026-12-30` so the demo and the
evaluation cases do not expire.
