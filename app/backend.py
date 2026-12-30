"""What the graph is allowed to ask of the outside world.

A Protocol, so the graph and its tools can be tested with a fake and never
need a database or a network. `app/db.py` is the real implementation.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Protocol, Sequence

from app.models import OrderSnapshot, PendingAction, PolicyChunk


class DuplicateRefund(Exception):
    """A refund already exists for this order or idempotency key."""


class RefundServiceError(Exception):
    """The refund service failed in a way worth retrying."""

    def __init__(self, message: str, *, kind: str = "error") -> None:
        super().__init__(message)
        self.kind = kind  # "unavailable" (503) or "timeout"


class Backend(Protocol):
    # --- reads ---------------------------------------------------------
    def get_order(self, order_id: str) -> OrderSnapshot | None: ...

    def search_policy(
        self, query: str, embedding: Sequence[float], k: int
    ) -> list[PolicyChunk]: ...

    def get_pending_action(self, action_id: str) -> PendingAction | None: ...

    # --- writes --------------------------------------------------------
    def create_pending_action(
        self,
        thread_id: str,
        order_id: str,
        amount: Decimal,
        breakdown: dict[str, Any],
        idempotency_key: str,
    ) -> PendingAction: ...

    def set_action_status(self, action_id: str, status: str) -> None: ...

    def record_refund(
        self, order_id: str, amount: Decimal, idempotency_key: str
    ) -> None:
        """Raises DuplicateRefund if one already exists."""

    def cancel_shipment(self, order_id: str) -> str:
        """Sets the shipment to cancelled. Returns the status it had before."""

    def restore_shipment(self, order_id: str, status: str) -> None: ...

    def record_escalation(self, order_id: str | None, reason: str) -> None: ...

    def record_metrics(
        self,
        thread_id: str,
        latency_ms: int,
        tokens_in: int,
        tokens_out: int,
        cost_usd: Decimal,
    ) -> None: ...

    # --- views for the UI ----------------------------------------------
    def list_orders(self) -> list[dict[str, Any]]: ...

    def list_refunds(self) -> list[dict[str, Any]]: ...

    def list_pending_actions(self) -> list[dict[str, Any]]: ...

    def list_escalations(self) -> list[dict[str, Any]]: ...

    def list_metrics(self) -> list[dict[str, Any]]: ...

    def reset_demo(self) -> None: ...
