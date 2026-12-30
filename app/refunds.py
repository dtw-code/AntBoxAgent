"""Executing an approved refund, with the chaos cases from CONTRACT.md.

This sits outside the graph on purpose: only the approve endpoint reaches it,
so no model output can ever cause a refund to run.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable, Protocol

from app import config
from app.backend import Backend, DuplicateRefund, RefundServiceError
from app.models import PendingAction, RefundAttempt

BACKOFF_SECONDS = (0.2, 0.5, 1.0)
log = logging.getLogger(__name__)


@dataclass
class Progress:
    """How far an execution got, so a failure can be cleaned up correctly."""

    money: str = "not_sent"  # "not_sent" | "unknown" | "sent"
    previous_status: str | None = None  # set once the shipment is cancelled
    attempts: list[RefundAttempt] = field(default_factory=list)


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
    """Run the refund. Whatever goes wrong, someone is told."""
    progress = Progress()
    try:
        return _attempt_refund(backend, service, action, progress, sleep)
    except Exception:  # anything the retry loop does not expect
        log.exception("refund for %s stopped midway", action.order_id)
        return _fail_safely(backend, action, progress)


def _attempt_refund(
    backend: Backend,
    service: RefundService,
    action: PendingAction,
    progress: Progress,
    sleep: Callable[[float], None],
) -> ExecutionResult:
    """Retry with backoff, at most 3 attempts, the same idempotency key each time.

    On final failure any shipment cancelled for this action is put back, an
    escalation is written, and the caller is told plainly.
    """
    backend.set_action_status(action.id, "executing")

    cancel_requested = bool(action.breakdown.get("cancel_shipment"))
    if cancel_requested:
        progress.previous_status = backend.cancel_shipment(action.order_id)

    previous_status, attempts = progress.previous_status, progress.attempts
    for attempt in range(1, config.MAX_REFUND_ATTEMPTS + 1):
        started = time.perf_counter()
        def took() -> int:
            return int(round((time.perf_counter() - started) * 1000))
        try:
            progress.money = "unknown"
            service.refund(action.order_id, action.amount, action.idempotency_key)
        except DuplicateRefund as exc:
            progress.money = "sent"
            # The money already went out. Treat it as done, never send twice.
            backend.set_action_status(action.id, "executed")
            attempts.append(RefundAttempt(attempt, True, "duplicate", ms=took()))
            return ExecutionResult(
                ok=True,
                status="duplicate",
                message=f"{action.order_id} was already refunded, so nothing was sent again. ({exc})",
                attempts=attempts,
            )
        except RefundServiceError as exc:
            progress.money = "not_sent"
            record = RefundAttempt(attempt, False, exc.kind, {"detail": str(exc)},
                                   ms=took())
            attempts.append(record)
            if attempt < config.MAX_REFUND_ATTEMPTS:
                backoff = BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)]
                record.waited_ms = int(backoff * 1000)
                sleep(backoff)
            continue

        progress.money = "sent"
        try:
            backend.record_refund(action.order_id, action.amount, action.idempotency_key)
        except DuplicateRefund:
            pass  # a retry landed twice at the service; the unique key held
        backend.set_action_status(action.id, "executed")
        attempts.append(RefundAttempt(attempt, True, ms=took()))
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


def _try(step: Callable[[], None]) -> bool:
    """One clean-up step. Its failure must not stop the remaining ones."""
    try:
        step()
        return True
    except Exception:
        log.exception("clean-up step failed")
        return False


def _fail_safely(
    backend: Backend, action: PendingAction, progress: Progress
) -> ExecutionResult:
    """Undo only what is certainly safe to undo, then escalate and say so."""
    restored: str | None = None
    # If money may have moved, restoring the shipment could give away both.
    previous = progress.previous_status
    if progress.money == "not_sent" and previous:
        if _try(lambda: backend.restore_shipment(action.order_id, previous)):
            restored = previous

    payment = {
        "not_sent": "No money was sent.",
        "unknown": "It is not known whether the payment went through.",
        "sent": "The payment went through but the records may be incomplete.",
    }[progress.money]
    shipment = ""
    if action.breakdown.get("cancel_shipment"):
        shipment = (
            f" Shipment restored to {restored}." if restored
            else " Check the shipment: it may be cancelled."
        )

    reason = f"Refund for {action.order_id} stopped on an unexpected error. {payment}{shipment}"
    flagged = _try(lambda: backend.record_escalation(action.order_id, reason))
    _try(lambda: backend.set_action_status(action.id, "escalated"))

    follow_up = (
        "A person has been asked to check it." if flagged
        else "It could not be flagged automatically, so please contact support."
    )
    return ExecutionResult(
        ok=False,
        status="escalated",
        message=f"Something went wrong with {action.order_id}. {payment} {follow_up}",
        attempts=progress.attempts,
        shipment_restored_to=restored,
    )


def recover_stuck_actions(backend: Backend) -> int:
    """Settle actions a crash left in "executing". Returns how many.

    Run at start-up. A recorded refund means it finished. Otherwise the payment
    state is unknown, so nothing is undone and a person is asked to check.
    """
    stuck = [a for a in backend.list_pending_actions() if a["status"] == "executing"]
    if not stuck:
        return 0
    refunded = {r["order_id"] for r in backend.list_refunds()}
    for row in stuck:
        action_id, order_id = str(row["id"]), row["order_id"]
        if order_id in refunded:
            backend.set_action_status(action_id, "executed")
            continue
        backend.record_escalation(
            order_id,
            f"Refund for {order_id} was interrupted by a restart. Check the payment "
            "and the shipment before doing anything.",
        )
        backend.set_action_status(action_id, "escalated")
    return len(stuck)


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
