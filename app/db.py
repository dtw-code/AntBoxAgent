"""Postgres implementation of Backend, over the Supabase session pooler."""
from __future__ import annotations

import json
import os
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Sequence

import psycopg
from psycopg.rows import dict_row

from app import config
from app.backend import DuplicateRefund
from app.models import (
    Account,
    Order,
    OrderSnapshot,
    PendingAction,
    PolicyChunk,
    Shipment,
)

ORDER_QUERY = """
select
  o.id, o.account_id, o.item, o.category, o.amount, o.shipping_fee,
  o.final_sale, o.defect_verified, o.ordered_at, o.customer_notes,
  a.name as account_name, a.email, a.tier, a.region,
  s.status as shipment_status, s.delivered_at,
  exists (select 1 from refunds r where r.order_id = o.id) as already_refunded,
  (select count(*) from refunds r join orders o2 on o2.id = r.order_id
     where o2.account_id = o.account_id and r.created_at >= %(cutoff)s)
    as recent_refund_count
from orders o
join accounts a on a.id = o.account_id
left join shipments s on s.order_id = o.id
where o.id = %(order_id)s
"""


class PostgresBackend:
    def __init__(self, dsn: str | None = None) -> None:
        self.dsn = dsn or os.environ["DATABASE_URL"]

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.dsn, row_factory=dict_row, autocommit=True)

    # --- reads ---------------------------------------------------------
    def get_order(self, order_id: str) -> OrderSnapshot | None:
        cutoff = config.as_of_date() - timedelta(
            days=config.ESCALATION_REFUND_WINDOW_DAYS
        )
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(ORDER_QUERY, {"order_id": order_id, "cutoff": cutoff})
            row = cur.fetchone()
        if row is None:
            return None
        return OrderSnapshot(
            order=Order(
                id=row["id"],
                account_id=row["account_id"],
                item=row["item"],
                category=row["category"],
                amount=Decimal(row["amount"]),
                shipping_fee=Decimal(row["shipping_fee"]),
                final_sale=row["final_sale"],
                defect_verified=row["defect_verified"],
                ordered_at=row["ordered_at"],
                customer_notes=row["customer_notes"] or "",
            ),
            account=Account(
                id=row["account_id"],
                name=row["account_name"],
                email=row["email"],
                tier=row["tier"],
                region=row["region"],
            ),
            shipment=Shipment(
                order_id=row["id"],
                status=row["shipment_status"] or "processing",
                delivered_at=row["delivered_at"],
            ),
            already_refunded=row["already_refunded"],
            recent_refund_count=int(row["recent_refund_count"]),
        )

    def search_policy(
        self, query: str, embedding: Sequence[float], k: int
    ) -> list[PolicyChunk]:
        vector = "[" + ",".join(f"{v:.8f}" for v in embedding) + "]"
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select * from search_policy(%s, %s::vector, %s)", (query, vector, k)
            )
            rows = cur.fetchall()
        return [
            PolicyChunk(
                doc_id=r["doc_id"],
                doc_title=r["doc_title"],
                section=r["section"],
                body=r["body"],
                score=float(r["score"]),
                keyword_rank=r["keyword_rank"],
                vector_rank=r["vector_rank"],
            )
            for r in rows
        ]

    def get_pending_action(self, action_id: str) -> PendingAction | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("select * from pending_actions where id = %s", (action_id,))
            row = cur.fetchone()
        if row is None:
            return None
        return PendingAction(
            id=str(row["id"]),
            thread_id=row["thread_id"],
            order_id=row["order_id"],
            amount=Decimal(row["amount"]),
            breakdown=row["breakdown"],
            idempotency_key=row["idempotency_key"],
            status=row["status"],
        )

    # --- writes --------------------------------------------------------
    def create_pending_action(
        self,
        thread_id: str,
        order_id: str,
        amount: Decimal,
        breakdown: dict[str, Any],
        idempotency_key: str,
    ) -> PendingAction:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                insert into pending_actions
                  (thread_id, order_id, amount, breakdown, idempotency_key)
                values (%s, %s, %s, %s, %s)
                on conflict (idempotency_key) do update
                  set thread_id = excluded.thread_id,
                      -- A cancelled proposal can be asked for again. Executed,
                      -- executing and escalated ones stay as they are.
                      status = case when pending_actions.status = 'rejected'
                                    then 'pending' else pending_actions.status end
                returning *
                """,
                (thread_id, order_id, amount, json.dumps(breakdown), idempotency_key),
            )
            row = cur.fetchone()
        assert row is not None
        return PendingAction(
            id=str(row["id"]),
            thread_id=row["thread_id"],
            order_id=row["order_id"],
            amount=Decimal(row["amount"]),
            breakdown=row["breakdown"],
            idempotency_key=row["idempotency_key"],
            status=row["status"],
        )

    def set_action_status(self, action_id: str, status: str) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "update pending_actions set status = %s where id = %s",
                (status, action_id),
            )

    def record_refund(
        self, order_id: str, amount: Decimal, idempotency_key: str
    ) -> None:
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    "insert into refunds (order_id, amount, idempotency_key)"
                    " values (%s, %s, %s)",
                    (order_id, amount, idempotency_key),
                )
        except psycopg.errors.UniqueViolation as exc:
            raise DuplicateRefund(f"{order_id} is already refunded") from exc

    def cancel_shipment(self, order_id: str) -> str:
        """Returns the status held before cancelling, so it can be restored."""
        with self._connect() as conn:
            conn.autocommit = False
            with conn.cursor() as cur:
                cur.execute(
                    "select status from shipments where order_id = %s for update",
                    (order_id,),
                )
                row = cur.fetchone()
                previous = (row or {}).get("status") or "processing"
                cur.execute(
                    "update shipments set status = 'cancelled', delivered_at = null"
                    " where order_id = %s",
                    (order_id,),
                )
            conn.commit()
        return previous

    def restore_shipment(self, order_id: str, status: str) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "update shipments set status = %s where order_id = %s",
                (status, order_id),
            )

    def record_escalation(self, order_id: str | None, reason: str) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "insert into escalations (order_id, reason) values (%s, %s)",
                (order_id, reason),
            )

    def record_metrics(
        self,
        thread_id: str,
        latency_ms: int,
        tokens_in: int,
        tokens_out: int,
        cost_usd: Decimal,
    ) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "insert into request_metrics"
                " (thread_id, latency_ms, tokens_in, tokens_out, cost_usd)"
                " values (%s, %s, %s, %s, %s)",
                (thread_id, latency_ms, tokens_in, tokens_out, cost_usd),
            )

    # --- views for the UI ----------------------------------------------
    def _rows(self, sql: str) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql)
            return [dict(row) for row in cur.fetchall()]

    def list_orders(self) -> list[dict[str, Any]]:
        return self._rows(
            """
            select o.id, o.item, o.category, o.amount, o.shipping_fee,
                   o.final_sale, o.defect_verified, o.ordered_at,
                   a.name as account, a.tier, a.region,
                   s.status, s.delivered_at,
                   exists (select 1 from refunds r where r.order_id = o.id) as refunded
            from orders o
            join accounts a on a.id = o.account_id
            left join shipments s on s.order_id = o.id
            order by o.id
            """
        )

    def list_refunds(self) -> list[dict[str, Any]]:
        return self._rows(
            "select order_id, amount, idempotency_key, created_at"
            " from refunds order by created_at desc"
        )

    def list_pending_actions(self) -> list[dict[str, Any]]:
        return self._rows(
            "select id, thread_id, order_id, amount, breakdown, status, created_at"
            " from pending_actions order by created_at desc"
        )

    def list_escalations(self) -> list[dict[str, Any]]:
        return self._rows(
            "select order_id, reason, created_at from escalations"
            " order by created_at desc"
        )

    def list_metrics(self) -> list[dict[str, Any]]:
        return self._rows(
            "select thread_id, latency_ms, tokens_in, tokens_out, cost_usd,"
            " created_at from request_metrics order by created_at"
        )

    def reset_demo(self) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("select reset_demo()")
