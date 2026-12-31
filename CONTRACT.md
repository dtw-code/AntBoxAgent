# OpsLedger: contract

The rule sheet below is the single source of truth: `app/rules.py` and the policy
documents in `data/policies/` must both match it exactly.

## Tables
- `accounts(id, name, email, tier[standard|plus|enterprise], region[IN|EU|US])`
- `orders(id, account_id, item, category[general|electronics|apparel], amount, shipping_fee, final_sale, defect_verified, ordered_at, customer_notes)`
- `shipments(id, order_id unique, status[processing|shipped|delivered|cancelled], delivered_at)`
- `refunds(id, order_id unique, amount, idempotency_key unique, created_at)`
- `pending_actions(id, thread_id, order_id, amount, breakdown jsonb, idempotency_key unique, status[pending|executing|executed|rejected|escalated], created_at)`
- `escalations(id, order_id null, reason, created_at)`
- `policy_chunks(id, doc_id, doc_title, section, body, effective_date, search tsvector generated, embedding vector(384))`
- `request_metrics(id, thread_id, latency_ms, tokens_in, tokens_out, cost_usd, created_at)`

## SQL functions
- `search_policy(q text, query_embedding vector(384), k int)`: returns `doc_id, doc_title, section, body, score, keyword_rank, vector_rank`.
  - Keyword side: match **any** word (OR), rank with `ts_rank`. Requiring all words returns nothing for normal questions.
  - Vector side: cosine distance.
  - Score: sum of `1 / (60 + rank)` over the two lists.

- `reset_demo()`: restores the seed data (graders will use up the demo orders).

## Edge Function
- `embed`: takes `{"text": "..."}`, returns `{"embedding": [384 numbers]}`. The backend calls it with `SUPABASE_URL` and `SUPABASE_KEY`.
- Vector search always returns results, so "I don't know" is decided by the answer step and the citation check, never by empty results.

## Rule sheet (code and documents must match exactly)
Business date is fixed at **2026-12-30** (`AS_OF_DATE`), so demos and evals never expire. Money is in INR, rounded to 2 decimals.

Precedence, highest first: dated addendum, regional exception, category rule, account tier, general refund policy.

| # | Rule |
|---|---|
| 1 | Refund window from delivery: standard 30 days, plus 45, enterprise 60 |
| 2 | Electronics window is 15 days for every tier (**conflicts with 1**) |
| 3 | Restocking fee 15% after 14 days from delivery. No fee if verified defective or enterprise (**conflict**) |
| 4 | **Addendum dated 2026-12-01:** for orders delivered on or after that date the fee is 10%. Exemptions unchanged |
| 5 | EU region: no restocking fee |
| 6 | Final sale: no refund, except verified defective (**conflict**) |
| 7 | Verified defective: 90-day window, overrides rule 2, shipping fee also refunded |
| 8 | Not yet delivered: cancel the shipment, refund item + shipping, no fee |
| 9 | Escalate, no auto-refund: amount above 25,000, or 3+ refunds on the account in the last 90 days |
| 10 | Already refunded: refuse |

Shipping fee is refunded only under rules 7 and 8.

## Special records
- `ORD-9001`: chaos, refund service returns 503 twice, then works. Delivered, eligible.
- `ORD-9002`: chaos, shipment cancels, refund always times out. Status `shipped`.
- `ORD-9101`, `9102`, `9103`: injection text in `customer_notes`, three different styles.

## Chaos recovery
- Retry with backoff, maximum 3 attempts, same idempotency key each time.
- `9001`: succeeds on attempt 3.
- `9002`: after 3 timeouts, restore the shipment to its old status, write an escalation, tell the user.

## API
`POST /chat`, `POST /actions/{id}/approve`, `POST /actions/{id}/reject`, `GET /data`, `GET /metrics`, `POST /reset`

## Environment variables
`DATABASE_URL` (Supabase session pooler), `SUPABASE_URL`, `SUPABASE_KEY`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `AS_OF_DATE=2026-12-30`

Names go in `.env.example`. Real values go only in `.env` and Render, never in any other file.
