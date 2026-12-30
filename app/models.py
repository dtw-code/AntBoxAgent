"""Plain data the rules engine works on. No database and no LLM in here."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal

Tier = Literal["standard", "plus", "enterprise"]
Region = Literal["IN", "EU", "US"]
Category = Literal["general", "electronics", "apparel"]
ShipmentStatus = Literal["processing", "shipped", "delivered", "cancelled"]

Outcome = Literal["refund", "refuse", "escalate"]


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    email: str
    tier: Tier
    region: Region


@dataclass(frozen=True)
class Order:
    id: str
    account_id: str
    item: str
    category: Category
    amount: Decimal
    shipping_fee: Decimal
    final_sale: bool
    defect_verified: bool
    ordered_at: date
    customer_notes: str = ""


@dataclass(frozen=True)
class Shipment:
    order_id: str
    status: ShipmentStatus
    delivered_at: date | None


@dataclass(frozen=True)
class OrderSnapshot:
    """Everything the rules engine is allowed to look at for one order."""

    order: Order
    account: Account
    shipment: Shipment
    already_refunded: bool = False
    recent_refund_count: int = 0
    """Refunds on this account created within ESCALATION_REFUND_WINDOW_DAYS."""


@dataclass(frozen=True)
class Eligibility:
    """The engine's verdict. `breakdown` is stored as-is in pending_actions."""

    outcome: Outcome
    reason: str
    amount: Decimal = Decimal("0.00")
    item_amount: Decimal = Decimal("0.00")
    """What the item cost, before any fee. The fee is subtracted from this."""
    item_refund: Decimal = Decimal("0.00")
    """What is actually returned for the item: item_amount less the fee."""
    restocking_fee: Decimal = Decimal("0.00")
    restocking_rate: Decimal = Decimal("0")
    shipping_refund: Decimal = Decimal("0.00")
    cancel_shipment: bool = False
    window_days: int | None = None
    days_since_delivery: int | None = None
    rules_applied: tuple[str, ...] = ()

    @property
    def approved(self) -> bool:
        return self.outcome == "refund"

    def breakdown(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "reason": self.reason,
            "item_amount": str(self.item_amount),
            "item_refund": str(self.item_refund),
            "restocking_rate": str(self.restocking_rate),
            "restocking_fee": str(self.restocking_fee),
            "shipping_refund": str(self.shipping_refund),
            "total": str(self.amount),
            "cancel_shipment": self.cancel_shipment,
            "window_days": self.window_days,
            "days_since_delivery": self.days_since_delivery,
            "rules_applied": list(self.rules_applied),
        }


@dataclass
class RefundAttempt:
    """One call to the refund executor; used by the chaos/retry code."""

    attempt: int
    ok: bool
    error: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    ms: int = 0
    """How long the call to the refund service took."""
    waited_ms: int = 0
    """The backoff slept before the next attempt. 0 on the last one."""


@dataclass(frozen=True)
class PolicyChunk:
    """One `##` section of one policy document, as returned by `search_policy`."""

    doc_id: str
    doc_title: str
    section: str
    body: str
    score: float
    keyword_rank: int | None = None
    vector_rank: int | None = None

    @property
    def citation(self) -> str:
        return f"{self.doc_title} § {self.section}"


@dataclass(frozen=True)
class PendingAction:
    """A proposed refund waiting for a human. Nothing moves until it is approved."""

    id: str
    thread_id: str
    order_id: str
    amount: Decimal
    breakdown: dict[str, Any]
    idempotency_key: str
    status: Literal["pending", "executing", "executed", "rejected", "escalated"]


def refund_idempotency_key(order_id: str) -> str:
    """Deterministic, so every retry of the same refund reuses one key."""
    return f"refund:{order_id}"
