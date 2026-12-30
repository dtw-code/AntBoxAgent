"""The tools the graph may call. Each one is small, typed and side-effect clear."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app import config
from app.backend import Backend
from app.embeddings import Embedder
from app.models import (
    Eligibility,
    OrderSnapshot,
    PendingAction,
    PolicyChunk,
    refund_idempotency_key,
)
from app.rules import evaluate
from app.safety import NotesCheck, inspect_notes


@dataclass
class OrderLookup:
    found: bool
    snapshot: OrderSnapshot | None
    notes: NotesCheck


def lookup_order(backend: Backend, order_id: str) -> OrderLookup:
    """Fetch one order. `customer_notes` is inspected here and never forwarded."""
    snapshot = backend.get_order(order_id)
    if snapshot is None:
        return OrderLookup(False, None, inspect_notes(""))
    return OrderLookup(True, snapshot, inspect_notes(snapshot.order.customer_notes))


def retrieve_policy(
    backend: Backend, embedder: Embedder, question: str, k: int | None = None
) -> list[PolicyChunk]:
    """Hybrid search: keywords and vectors, merged by RRF inside Postgres."""
    embedding = embedder.embed(question)
    return backend.search_policy(question, embedding, k or config.RETRIEVAL_K)


def check_eligibility(
    snapshot: OrderSnapshot, as_of: date | None = None
) -> Eligibility:
    """Pure rules. Kept as a tool so the trace records it as its own step."""
    return evaluate(snapshot, as_of=as_of)


def propose_action(
    backend: Backend, thread_id: str, snapshot: OrderSnapshot, eligibility: Eligibility
) -> PendingAction:
    """Write a pending action. This moves no money; approval does that."""
    if not eligibility.approved:
        raise ValueError("only an approved eligibility may be proposed")
    return backend.create_pending_action(
        thread_id=thread_id,
        order_id=snapshot.order.id,
        amount=eligibility.amount,
        breakdown=eligibility.breakdown(),
        idempotency_key=refund_idempotency_key(snapshot.order.id),
    )


def escalate(backend: Backend, order_id: str | None, reason: str) -> None:
    backend.record_escalation(order_id, reason)
