"""In-memory stand-ins, so the graph is tested without Postgres or a model."""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any, Callable, Sequence

from app.backend import DuplicateRefund
from app.embeddings import DIMENSIONS
from app.llm import LLMResult
from app.models import OrderSnapshot, PendingAction, PolicyChunk


class FakeBackend:
    def __init__(self, orders: dict[str, OrderSnapshot] | None = None,
                 chunks: Sequence[PolicyChunk] = ()) -> None:
        self.orders = dict(orders or {})
        self.chunks = list(chunks)
        self.actions: dict[str, PendingAction] = {}
        self.refunds: dict[str, Decimal] = {}
        self.refund_keys: set[str] = set()
        self.escalations: list[tuple[str | None, str]] = []
        self.metrics: list[dict[str, Any]] = []
        self.shipment_writes: list[tuple[str, str]] = []
        self.searches: list[str] = []

    # --- reads ---
    def get_order(self, order_id: str) -> OrderSnapshot | None:
        return self.orders.get(order_id)

    def search_policy(self, query: str, embedding: Sequence[float], k: int):
        self.searches.append(query)
        assert len(embedding) == DIMENSIONS
        return self.chunks[:k]

    def get_pending_action(self, action_id: str) -> PendingAction | None:
        return self.actions.get(action_id)

    # --- writes ---
    def create_pending_action(self, thread_id, order_id, amount, breakdown,
                              idempotency_key) -> PendingAction:
        for existing in self.actions.values():
            if existing.idempotency_key == idempotency_key:
                if existing.status == "rejected":
                    self.set_action_status(existing.id, "pending")
                return self.actions[existing.id]
        action = PendingAction(
            id=str(uuid.uuid4()), thread_id=thread_id, order_id=order_id,
            amount=amount, breakdown=json.loads(json.dumps(breakdown)),
            idempotency_key=idempotency_key, status="pending",
        )
        self.actions[action.id] = action
        return action

    def set_action_status(self, action_id: str, status: str) -> None:
        old = self.actions[action_id]
        self.actions[action_id] = PendingAction(
            old.id, old.thread_id, old.order_id, old.amount, old.breakdown,
            old.idempotency_key, status,  # type: ignore[arg-type]
        )

    def record_refund(self, order_id, amount, idempotency_key) -> None:
        if order_id in self.refunds or idempotency_key in self.refund_keys:
            raise DuplicateRefund(order_id)
        self.refunds[order_id] = amount
        self.refund_keys.add(idempotency_key)

    def cancel_shipment(self, order_id: str) -> str:
        snapshot = self.orders[order_id]
        previous = snapshot.shipment.status
        self.shipment_writes.append((order_id, "cancelled"))
        return previous

    def restore_shipment(self, order_id: str, status: str) -> None:
        self.shipment_writes.append((order_id, status))

    def record_escalation(self, order_id: str | None, reason: str) -> None:
        self.escalations.append((order_id, reason))

    def record_metrics(self, thread_id, latency_ms, tokens_in, tokens_out,
                       cost_usd) -> None:
        self.metrics.append({
            "thread_id": thread_id, "latency_ms": latency_ms,
            "tokens_in": tokens_in, "tokens_out": tokens_out,
            "cost_usd": str(cost_usd),
        })

    # --- views ---
    def list_orders(self) -> list[dict[str, Any]]:
        return [
            {
                "id": s.order.id, "item": s.order.item, "category": s.order.category,
                "amount": str(s.order.amount), "shipping_fee": str(s.order.shipping_fee),
                "final_sale": s.order.final_sale,
                "defect_verified": s.order.defect_verified,
                "ordered_at": str(s.order.ordered_at),
                "account": s.account.name, "tier": s.account.tier,
                "region": s.account.region, "status": s.shipment.status,
                "delivered_at": str(s.shipment.delivered_at or ""),
                "refunded": s.order.id in self.refunds,
            }
            for s in sorted(self.orders.values(), key=lambda s: s.order.id)
        ]

    def list_refunds(self) -> list[dict[str, Any]]:
        return [{"order_id": k, "amount": str(v), "created_at": "2026-12-30T12:00:00"}
                for k, v in self.refunds.items()]

    def list_pending_actions(self) -> list[dict[str, Any]]:
        return [
            {"id": a.id, "thread_id": a.thread_id, "order_id": a.order_id,
             "amount": str(a.amount), "breakdown": a.breakdown, "status": a.status}
            for a in self.actions.values()
        ]

    def list_escalations(self) -> list[dict[str, Any]]:
        return [{"order_id": o, "reason": r} for o, r in self.escalations]

    def list_metrics(self) -> list[dict[str, Any]]:
        return list(self.metrics)

    def reset_demo(self) -> None:
        self.reset_calls = getattr(self, "reset_calls", 0) + 1
        self.actions.clear()
        self.refunds.clear()
        self.refund_keys.clear()
        self.escalations.clear()
        self.shipment_writes.clear()


class FakeEmbedder:
    def embed(self, text: str) -> list[float]:
        return [0.0] * DIMENSIONS


class ScriptedLLM:
    """Returns the next canned reply. Records every prompt it was given."""

    def __init__(self, replies: Sequence[str | Callable[[str, str], str]]) -> None:
        self.replies = list(replies)
        self.prompts: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> LLMResult:
        self.prompts.append((system, user))
        if not self.replies:
            raise AssertionError("the graph called the model more often than expected")
        reply = self.replies.pop(0)
        text = reply(system, user) if callable(reply) else reply
        return LLMResult(text=text, tokens_in=len(user) // 4, tokens_out=len(text) // 4)

    @property
    def everything_sent(self) -> str:
        return "\n".join(s + "\n" + u for s, u in self.prompts)


def chunk(doc: str, section: str, body: str, score: float = 0.5) -> PolicyChunk:
    return PolicyChunk(doc_id=doc.lower().replace(" ", "-"), doc_title=doc,
                       section=section, body=body, score=score)
