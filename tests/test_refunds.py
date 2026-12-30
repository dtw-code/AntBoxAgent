"""The executor: retries, idempotency and the two seeded chaos orders."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.backend import DuplicateRefund, RefundServiceError
from app.models import PendingAction, refund_idempotency_key
from app.refunds import ChaosRefundService, execute_refund
from tests.factories import snapshot
from tests.fakes import FakeBackend

SLEPT: list[float] = []


def no_sleep(seconds: float) -> None:
    SLEPT.append(seconds)


def action(order_id: str, amount: str = "850", cancel: bool = False) -> PendingAction:
    return PendingAction(
        id="act-1", thread_id="t", order_id=order_id, amount=Decimal(amount),
        breakdown={"cancel_shipment": cancel},
        idempotency_key=refund_idempotency_key(order_id), status="pending",
    )


def backend_with(order_id: str, status: str = "delivered") -> FakeBackend:
    days = None if status in ("processing", "shipped") else 5
    snap = snapshot(order_id=order_id, status=status, days=days)
    backend = FakeBackend({order_id: snap})
    backend.actions["act-1"] = action(order_id)
    return backend


@pytest.fixture(autouse=True)
def clear_sleeps():
    SLEPT.clear()


def test_a_clean_refund_succeeds_on_the_first_attempt() -> None:
    backend = backend_with("ORD-9201")
    result = execute_refund(backend, ChaosRefundService(), action("ORD-9201"),
                            sleep=no_sleep)
    assert result.ok and result.status == "executed"
    assert len(result.attempts) == 1
    assert backend.refunds["ORD-9201"] == Decimal("850")
    assert backend.actions["act-1"].status == "executed"


def test_ord_9001_recovers_on_the_third_attempt() -> None:
    backend = backend_with("ORD-9001")
    result = execute_refund(backend, ChaosRefundService(), action("ORD-9001"),
                            sleep=no_sleep)
    assert result.ok and result.status == "executed"
    assert len(result.attempts) == 3
    assert [a.error for a in result.attempts] == ["unavailable", "unavailable", None]
    assert "attempt 3" in result.message
    assert len(SLEPT) == 2, "backoff between attempts, not after the last one"


def test_ord_9002_gives_up_restores_the_shipment_and_escalates() -> None:
    backend = backend_with("ORD-9002", status="shipped")
    backend.actions["act-1"] = action("ORD-9002", cancel=True)
    result = execute_refund(backend, ChaosRefundService(),
                            action("ORD-9002", cancel=True), sleep=no_sleep)

    assert not result.ok and result.status == "escalated"
    assert len(result.attempts) == 3
    assert result.shipment_restored_to == "shipped"
    assert backend.shipment_writes == [("ORD-9002", "cancelled"), ("ORD-9002", "shipped")]
    assert backend.refunds == {}, "nothing may be charged when every attempt failed"
    assert backend.escalations and "failed 3 times" in backend.escalations[0][1]
    assert backend.actions["act-1"].status == "escalated"
    assert "nothing was charged" in result.message


def test_retries_reuse_one_idempotency_key() -> None:
    seen: list[str] = []

    class Recorder:
        def __init__(self) -> None:
            self.calls = 0

        def refund(self, order_id, amount, idempotency_key):
            seen.append(idempotency_key)
            self.calls += 1
            if self.calls < 3:
                raise RefundServiceError("503", kind="unavailable")

    backend = backend_with("ORD-9001")
    execute_refund(backend, Recorder(), action("ORD-9001"), sleep=no_sleep)
    assert seen == ["refund:ORD-9001"] * 3


def test_a_second_approval_does_not_pay_twice() -> None:
    backend = backend_with("ORD-9201")
    first = execute_refund(backend, ChaosRefundService(), action("ORD-9201"),
                           sleep=no_sleep)
    second = execute_refund(backend, ChaosRefundService(), action("ORD-9201"),
                            sleep=no_sleep)
    assert first.status == "executed"
    assert second.ok and second.status == "executed"
    assert len(backend.refunds) == 1
    assert backend.refunds["ORD-9201"] == Decimal("850")


def test_a_duplicate_at_the_service_is_reported_not_retried() -> None:
    class AlreadyDone:
        def refund(self, order_id, amount, idempotency_key):
            raise DuplicateRefund(order_id)

    backend = backend_with("ORD-9201")
    result = execute_refund(backend, AlreadyDone(), action("ORD-9201"), sleep=no_sleep)
    assert result.ok and result.status == "duplicate"
    assert len(result.attempts) == 1
    assert backend.refunds == {}


def test_chaos_can_be_switched_off_for_a_clean_demo() -> None:
    backend = backend_with("ORD-9002", status="shipped")
    result = execute_refund(backend, ChaosRefundService(enabled=False),
                            action("ORD-9002"), sleep=no_sleep)
    assert result.ok and len(result.attempts) == 1


def test_retries_never_exceed_the_cap() -> None:
    class AlwaysDown:
        def __init__(self) -> None:
            self.calls = 0

        def refund(self, order_id, amount, idempotency_key):
            self.calls += 1
            raise RefundServiceError("down", kind="timeout")

    service = AlwaysDown()
    backend = backend_with("ORD-9201")
    execute_refund(backend, service, action("ORD-9201"), sleep=no_sleep)
    assert service.calls == 3
