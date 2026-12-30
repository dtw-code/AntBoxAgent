"""Never a half-finished change that nobody is told about."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import api
from app.refunds import ChaosRefundService, execute_refund, recover_stuck_actions
from tests.test_refunds import action, backend_with, no_sleep


def started(order_id: str, **kwargs):
    backend = backend_with(order_id, **kwargs)
    item = action(order_id, **({"cancel": True} if kwargs.get("status") == "shipped" else {}))
    backend.actions[item.id] = item
    return backend, item


def broken(*_args, **_kwargs):
    raise ConnectionError("database went away")


class Crashes:
    def refund(self, order_id, amount, idempotency_key):
        raise RuntimeError("unexpected")


def test_an_unknown_payment_error_escalates_and_leaves_the_shipment() -> None:
    backend, item = started("ORD-9002", status="shipped")
    result = execute_refund(backend, Crashes(), item, sleep=no_sleep)
    assert not result.ok and result.status == "escalated"
    assert backend.escalations and backend.actions[item.id].status == "escalated"
    assert backend.shipment_writes == [("ORD-9002", "cancelled")], "may have paid"
    assert "nothing was charged" not in result.message


def test_a_failure_before_payment_restores_the_shipment() -> None:
    backend, item = started("ORD-9002", status="shipped")

    def sleep(_seconds):
        raise RuntimeError("interrupted between retries")

    result = execute_refund(backend, ChaosRefundService(), item, sleep=sleep)
    assert result.shipment_restored_to == "shipped"
    assert backend.escalations


def test_paid_but_not_recorded_is_escalated_and_not_undone() -> None:
    backend, item = started("ORD-9002", status="shipped")
    backend.record_refund = broken
    result = execute_refund(backend, ChaosRefundService(enabled=False), item, sleep=no_sleep)
    assert not result.ok
    assert "went through" in backend.escalations[0][1]
    assert backend.shipment_writes == [("ORD-9002", "cancelled")]


def test_the_customer_is_told_even_if_the_escalation_cannot_be_saved() -> None:
    backend, item = started("ORD-9201")
    backend.record_refund = backend.record_escalation = broken
    result = execute_refund(backend, ChaosRefundService(), item, sleep=no_sleep)
    assert not result.ok and "contact support" in result.message


@pytest.mark.parametrize("paid, expected", [(False, "escalated"), (True, "executed")])
def test_an_action_left_executing_by_a_crash_is_settled(paid, expected) -> None:
    backend, item = started("ORD-9201")
    backend.set_action_status(item.id, "executing")
    if paid:
        backend.record_refund(item.order_id, item.amount, item.idempotency_key)

    assert recover_stuck_actions(backend) == 1
    assert backend.actions[item.id].status == expected
    assert bool(backend.escalations) is not paid
    assert recover_stuck_actions(backend) == 0


def test_the_app_settles_stuck_actions_when_it_starts(monkeypatch) -> None:
    backend, item = started("ORD-9201")
    backend.set_action_status(item.id, "executing")
    box = SimpleNamespace(backend=backend, chaos_enabled=True)
    monkeypatch.setattr(api, "build_from_env", lambda: box)

    TestClient(api.create_app()).get("/data")
    assert backend.actions[item.id].status == "escalated"
