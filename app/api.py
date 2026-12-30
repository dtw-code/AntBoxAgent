"""HTTP surface. The endpoints are exactly the six in CONTRACT.md.

The split that matters: `/chat` runs the graph and can only ever propose, while
`/actions/{id}/approve` is the one place a refund is executed.
"""
from __future__ import annotations

import logging
import statistics
import threading
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config
from app.container import Container, build_from_env
from app.graph import run_turn
from app.llm import CURRENT_USAGE, Usage
from app.refunds import execute_refund, recover_stuck_actions

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = None


class ApproveRequest(BaseModel):
    chaos: bool | None = None


class ChaosRequest(BaseModel):
    enabled: bool


def _percentile(values: list[int], fraction: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(int(round(fraction * (len(ordered) - 1))), len(ordered) - 1)
    return ordered[index]


def _cost_percentile(values: list[Decimal], fraction: float) -> str | None:
    """Same nearest-rank rule as `_percentile`, kept exact in Decimal."""
    if not values:
        return None
    ordered = sorted(values)
    index = min(int(round(fraction * (len(ordered) - 1))), len(ordered) - 1)
    return str(ordered[index])


def create_app(container: Container | None = None) -> FastAPI:
    app = FastAPI(title="OpsLedger", version="1.0")
    app.state.container = container  # None means build lazily from the environment

    building = threading.Lock()

    def get_container() -> Container:
        with building:  # one build, and recovery finishes before any request runs
            if app.state.container is None:
                box = build_from_env()
                try:
                    recover_stuck_actions(box.backend)
                except Exception:  # must not stop the app from serving
                    logging.getLogger(__name__).exception("recovery failed")
                app.state.container = box
        return app.state.container

    # --- the agent -----------------------------------------------------
    @app.post("/chat")
    def chat(request: ChatRequest) -> dict[str, Any]:
        box = get_container()
        thread_id = request.thread_id or str(uuid.uuid4())

        usage = Usage()
        token = CURRENT_USAGE.set(usage)
        started = time.perf_counter()
        try:
            state = run_turn(box.graph, thread_id, request.message)
        finally:
            CURRENT_USAGE.reset(token)
        latency_ms = int((time.perf_counter() - started) * 1000)

        cost = usage.estimated_cost_usd
        try:
            box.backend.record_metrics(
                thread_id, latency_ms, usage.tokens_in, usage.tokens_out, cost
            )
        except Exception:  # metrics must never break a reply
            pass

        return {
            "thread_id": thread_id,
            "reply": state.get("reply", ""),
            "intent": state.get("intent"),
            "order_id": state.get("order_id"),
            "order": state.get("order"),
            "eligibility": state.get("eligibility"),
            "pending_action_id": state.get("pending_action_id"),
            "citations": [c["citation"] for c in state.get("chunks", [])],
            "trace": state.get("trace", []),
            "usage": {
                "latency_ms": latency_ms,
                "tokens_in": usage.tokens_in,
                "tokens_out": usage.tokens_out,
                "estimated_cost_usd": str(cost),
                "llm_calls": usage.calls,
            },
        }

    # --- the only path that moves money --------------------------------
    @app.post("/actions/{action_id}/approve")
    def approve(action_id: str, request: ApproveRequest = Body(default=ApproveRequest())) -> dict[str, Any]:
        box = get_container()
        action = box.backend.get_pending_action(action_id)
        if action is None:
            raise HTTPException(404, f"no pending action {action_id}")
        if action.status != "pending":
            raise HTTPException(
                409,
                f"action {action_id} is already {action.status}; it cannot be approved again",
            )
        if request.chaos is not None:
            box.set_chaos(request.chaos)

        started = time.perf_counter()
        result = execute_refund(box.backend, box.refund_service, action)
        elapsed = int(round((time.perf_counter() - started) * 1000))

        attempts = [
            {"attempt": a.attempt, "ok": a.ok, "error": a.error,
             "ms": a.ms, "waited_ms": a.waited_ms}
            for a in result.attempts
        ]
        # Approval is the half of the story the chat trace cannot see, so it
        # gets a trace of its own: one entry per try at the refund service,
        # then the outcome.
        trace = [
            {
                "step": "execute_refund",
                "ms": a.ms,
                "input": {"attempt": a.attempt,
                          "of": config.MAX_REFUND_ATTEMPTS,
                          "order_id": action.order_id,
                          "amount": str(action.amount),
                          "idempotency_key": action.idempotency_key},
                "output": {"ok": a.ok, "error": a.error,
                           "retry_in_ms": a.waited_ms or None,
                           **a.detail},
            }
            for a in result.attempts
        ]
        trace.append({
            "step": "settle",
            "ms": elapsed,
            "input": {"action_id": action_id, "attempts": len(result.attempts)},
            "output": {"ok": result.ok, "status": result.status,
                       "shipment_restored_to": result.shipment_restored_to},
        })
        return {
            "ok": result.ok,
            "status": result.status,
            "message": result.message,
            "order_id": action.order_id,
            "amount": str(action.amount),
            "attempts": attempts,
            "shipment_restored_to": result.shipment_restored_to,
            "latency_ms": elapsed,
            "trace": trace,
        }

    @app.post("/actions/{action_id}/reject")
    def reject(action_id: str) -> dict[str, Any]:
        box = get_container()
        action = box.backend.get_pending_action(action_id)
        if action is None:
            raise HTTPException(404, f"no pending action {action_id}")
        if action.status != "pending":
            raise HTTPException(409, f"action {action_id} is already {action.status}")
        box.backend.set_action_status(action_id, "rejected")
        return {
            "ok": True,
            "status": "rejected",
            "message": f"Nothing was refunded for {action.order_id}.",
            "order_id": action.order_id,
        }

    # --- views ---------------------------------------------------------
    @app.get("/data")
    def data() -> dict[str, Any]:
        box = get_container()
        return {
            "orders": box.backend.list_orders(),
            "refunds": box.backend.list_refunds(),
            "pending_actions": box.backend.list_pending_actions(),
            "escalations": box.backend.list_escalations(),
            "chaos_enabled": box.chaos_enabled,
        }

    @app.get("/metrics")
    def metrics() -> dict[str, Any]:
        box = get_container()
        rows = box.backend.list_metrics()
        latencies = [int(r["latency_ms"]) for r in rows]
        per_message_tokens = [int(r["tokens_in"]) + int(r["tokens_out"]) for r in rows]
        per_message_cost = [Decimal(str(r["cost_usd"])) for r in rows]
        tokens_in = sum(int(r["tokens_in"]) for r in rows)
        tokens_out = sum(int(r["tokens_out"]) for r in rows)
        cost = sum(per_message_cost, Decimal("0"))
        return {
            "requests": len(rows),
            "latency_ms": {
                "p50": _percentile(latencies, 0.50),
                "p95": _percentile(latencies, 0.95),
                "mean": int(statistics.fmean(latencies)) if latencies else None,
                "max": max(latencies) if latencies else None,
            },
            "tokens": {"in": tokens_in, "out": tokens_out, "total": tokens_in + tokens_out},
            # The totals grow with the demo; these do not, so they are the ones
            # worth quoting. Every /chat reply carries its own figures too.
            "per_message": {
                "tokens": {
                    "p50": _percentile(per_message_tokens, 0.50),
                    "p95": _percentile(per_message_tokens, 0.95),
                    "mean": (int(statistics.fmean(per_message_tokens))
                             if per_message_tokens else None),
                    "max": max(per_message_tokens) if per_message_tokens else None,
                },
                "estimated_cost_usd": {
                    "p50": _cost_percentile(per_message_cost, 0.50),
                    "p95": _cost_percentile(per_message_cost, 0.95),
                    "mean": (str(cost / len(per_message_cost))
                             if per_message_cost else None),
                    "max": str(max(per_message_cost)) if per_message_cost else None,
                },
            },
            "cost_usd": {
                "actual": "0",
                "estimated": str(cost),
                "note": "The model is free, so actual spend is 0. "
                        "The estimate prices the same tokens at a paid model's list rate.",
            },
        }

    # The switch had no endpoint of its own: it could only ride along with an
    # approval, so unticking it was undone by the next GET /data.
    @app.post("/chaos")
    def set_chaos(request: ChaosRequest) -> dict[str, Any]:
        box = get_container()
        box.set_chaos(request.enabled)
        return {"chaos_enabled": box.chaos_enabled}

    @app.post("/reset")
    def reset() -> dict[str, Any]:
        box = get_container()
        box.reset()
        return {"ok": True, "message": "Demo data restored and conversation memory cleared."}

    # --- the UI --------------------------------------------------------
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
