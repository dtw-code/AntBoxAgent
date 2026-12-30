-- Run once on the empty OpsLedger project, before seed.sql.
begin;
create schema if not exists extensions;
create extension if not exists vector with schema extensions;
set local search_path = public, extensions, pg_catalog;

create table accounts (
  id text primary key, name text not null, email text not null unique,
  tier text not null check (tier in ('standard','plus','enterprise')),
  region text not null check (region in ('IN','EU','US'))
);
create table orders (
  id text primary key, account_id text not null references accounts,
  item text not null, category text not null check (category in ('general','electronics','apparel')),
  amount numeric(12,2) not null check (amount >= 0),
  shipping_fee numeric(12,2) not null check (shipping_fee >= 0),
  final_sale boolean not null default false, defect_verified boolean not null default false,
  ordered_at date not null, customer_notes text not null default ''
);
create index orders_account on orders(account_id);
create table shipments (
  id uuid primary key default gen_random_uuid(), order_id text not null unique references orders,
  status text not null check (status in ('processing','shipped','delivered','cancelled')),
  delivered_at date, check ((status = 'delivered') = (delivered_at is not null))
);
create table refunds (
  id uuid primary key default gen_random_uuid(), order_id text not null unique references orders,
  amount numeric(12,2) not null check (amount >= 0), idempotency_key text not null unique,
  created_at timestamptz not null default now()
);
create table pending_actions (
  id uuid primary key default gen_random_uuid(), thread_id text not null, order_id text not null references orders,
  amount numeric(12,2) not null check (amount >= 0), breakdown jsonb not null,
  idempotency_key text not null unique, status text not null default 'pending'
    check (status in ('pending','executing','executed','rejected','escalated')),
  created_at timestamptz not null default now()
);
create index pending_actions_order on pending_actions(order_id);
create table escalations (
  id uuid primary key default gen_random_uuid(), order_id text references orders,
  reason text not null, created_at timestamptz not null default now()
);
create index escalations_order on escalations(order_id);
create table request_metrics (
  id uuid primary key default gen_random_uuid(), thread_id text not null, latency_ms integer not null,
  tokens_in integer not null, tokens_out integer not null, cost_usd numeric(16,10) not null,
  created_at timestamptz not null default now()
);
create table policy_chunks (
  id uuid primary key default gen_random_uuid(), doc_id text not null, doc_title text not null,
  section text not null, body text not null, effective_date date,
  search tsvector generated always as
    (to_tsvector('english', doc_title || ' ' || section || ' ' || body)) stored,
  embedding vector(384) not null, unique (doc_id, section)
);
create index policy_chunks_search on policy_chunks using gin(search);

create function search_policy(q text, query_embedding vector(384), k integer)
returns table(doc_id text, doc_title text, section text, body text, score double precision,
              keyword_rank bigint, vector_rank bigint)
language sql stable security invoker set search_path = pg_catalog, public, extensions as $$
  with terms as (
    select string_agg(quote_literal(term), ' | ')::tsquery as query
    from unnest(tsvector_to_array(to_tsvector('english', q))) as words(term)
  ), keywords as (
    select p.id, row_number() over (order by ts_rank(p.search, terms.query) desc, p.doc_id, p.section) as r
    from public.policy_chunks p cross join terms where p.search @@ terms.query
  ), vectors as (
    select p.id, row_number() over (order by p.embedding <=> query_embedding, p.doc_id, p.section) as r
    from public.policy_chunks p where query_embedding is not null
  )
  select p.doc_id, p.doc_title, p.section, p.body,
    coalesce(1.0::float8 / (60 + kw.r), 0) + coalesce(1.0::float8 / (60 + v.r), 0) as score,
    kw.r, v.r
  from public.policy_chunks p left join keywords kw using(id) left join vectors v using(id)
  where kw.r is not null or v.r is not null
  order by score desc, p.doc_id, p.section limit greatest(k, 0)
$$;

create schema opsledger_seed;
revoke all on schema opsledger_seed from public, anon, authenticated;
create table opsledger_seed.accounts (like public.accounts including defaults including constraints);
create table opsledger_seed.orders (like public.orders including defaults including constraints);
create table opsledger_seed.shipments (like public.shipments including defaults including constraints);
create table opsledger_seed.refunds (like public.refunds including defaults including constraints);
create function reset_demo() returns void language plpgsql security invoker
set search_path = pg_catalog as $$
begin
  if not exists (select from opsledger_seed.orders) then
    raise exception 'Load seed.sql before resetting the demo';
  end if;
  truncate public.pending_actions, public.escalations, public.request_metrics,
    public.refunds, public.shipments, public.orders, public.accounts;
  insert into public.accounts select * from opsledger_seed.accounts;
  insert into public.orders select * from opsledger_seed.orders;
  insert into public.shipments select * from opsledger_seed.shipments;
  insert into public.refunds select * from opsledger_seed.refunds;
end
$$;
alter table accounts enable row level security;
alter table orders enable row level security;
alter table shipments enable row level security;
alter table refunds enable row level security;
alter table pending_actions enable row level security;
alter table escalations enable row level security;
alter table request_metrics enable row level security;
alter table policy_chunks enable row level security;
revoke all on accounts, orders, shipments, refunds, pending_actions, escalations,
  request_metrics, policy_chunks from public, anon, authenticated;
revoke execute on function reset_demo(), search_policy(text, vector, integer)
  from public, anon, authenticated;
commit;
