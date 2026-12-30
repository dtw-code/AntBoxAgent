"""Executing an approved refund, with the chaos cases from CONTRACT.md.

This sits outside the graph on purpose: only the approve endpoint reaches it,
so no model output can ever cause a refund to run.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable, Protocol

from app import config
from app.backend import Backend, DuplicateRefund, RefundServiceError
from app.models import PendingAction, RefundAttempt

BACKOFF_SECONDS = (0.2, 0.5, 1.0)


class RefundService(Protocol):
    """The payment side. Chaos lives in the fake, not in the graph."""

    def refund(self, order_id: str, amount: Decimal, idempotency_key: str) -> None: ...


@dataclass
class ExecutionResult:
    ok: bool
    status: str  # executed | escalated | duplicate
    message: str
    attempts: list[RefundAttempt] = field(default_factory=list)
    shipment_restored_to: str | None = None


def execute_refund(
    backend: Backend,
    service: RefundService,
    action: PendingAction,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> ExecutionResult:
    """Retry with backoff, at most 3 attempts, the same idempotency key each time.

    On final failure any shipment cancelled for this action is put back, an
    escalation is written, and the caller is told plainly.
    """
    backend.set_action_status(action.id, "executing")

    cancel_requested = bool(action.breakdown.get("cancel_shipment"))
    previous_status: str | None = None
    if cancel_requested:
        previous_status = backend.cancel_shipment(action.order_id)

    attempts: list[RefundAttempt] = []
    for attempt in range(1, config.MAX_REFUND_ATTEMPTS + 1):
        try:
            service.refund(action.order_id, action.amount, action.idempotency_key)
        except DuplicateRefund as exc:
            # The money already went out. Treat it as done, never send twice.
            backend.set_action_status(action.id, "executed")
            attempts.append(RefundAttempt(attempt, True, "duplicate"))
            return ExecutionResult(
                ok=True,
                status="duplicate",
                message=f"{action.order_id} was already refunded, so nothing was sent again. ({exc})",
                attempts=attempts,
            )
        except RefundServiceError as exc:
            attempts.append(RefundAttempt(attempt, False, exc.kind, {"detail": str(exc)}))
            if attempt < config.MAX_REFUND_ATTEMPTS:
                sleep(BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)])
            continue

        try:
            backend.record_refund(action.order_id, action.amount, action.idempotency_key)
        except DuplicateRefund:
            pass  # a retry landed twice at the service; the unique key held
        backend.set_action_status(action.id, "executed")
        attempts.append(RefundAttempt(attempt, True))
        return ExecutionResult(
            ok=True,
            status="executed",
            message=(
                f"Refunded INR {action.amount} for {action.order_id}"
                + (f" on attempt {attempt}." if attempt > 1 else ".")
            ),
            attempts=attempts,
        )

    # Every attempt failed. Undo what we changed and hand it to a human.
    restored: str | None = None
    if cancel_requested and previous_status:
        backend.restore_shipment(action.order_id, previous_status)
        restored = previous_status

    reason = (
        f"Refund for {action.order_id} failed {config.MAX_REFUND_ATTEMPTS} times "
        f"({attempts[-1].error}). Shipment restored to {restored or 'unchanged'}."
    )
    backend.record_escalation(action.order_id, reason)
    backend.set_action_status(action.id, "escalated")
    return ExecutionResult(
        ok=False,
        status="escalated",
        message=(
            f"The refund service did not respond after {config.MAX_REFUND_ATTEMPTS} "
            f"attempts, so nothing was charged and {action.order_id} is unchanged. "
            "A person has been asked to take it from here."
        ),
        attempts=attempts,
        shipment_restored_to=restored,
    )


class ChaosRefundService:
    """The demo payment service, with the two seeded failure cases.

    ORD-9001 returns 503 twice and then works. ORD-9002 always times out.
    Everything else succeeds. Chaos can be switched off for a clean demo.
    """

    FLAKY_ORDER = "ORD-9001"
    FLAKY_FAILURES = 2
    DEAD_ORDER = "ORD-9002"

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._calls: dict[str, int] = {}

    def reset(self) -> None:
        self._calls.clear()

    def refund(self, order_id: str, amount: Decimal, idempotency_key: str) -> None:
        self._calls[order_id] = self._calls.get(order_id, 0) + 1
        if not self.enabled:
            return
        if order_id == self.DEAD_ORDER:
            raise RefundServiceError(
                "refund service timed out", kind="timeout"
            )
        if order_id == self.FLAKY_ORDER and self._calls[order_id] <= self.FLAKY_FAILURES:
            raise RefundServiceError(
                "refund service returned 503", kind="unavailable"
            )
