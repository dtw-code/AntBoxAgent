r"""The agent: one LangGraph graph, no multi-agent, no open-ended loop.

      understand
          |-- policy_question -> retrieve -> answer -> compose
          |                                    \-- no citations -> escalate
          |-- refund_request, no ID ---------------------------> ask_for_order
          |-- refund_request ---> lookup -> eligibility -+-> propose -> compose
          |                          \-- not found -> compose
          \-- other ------------------------------------------> escalate

Every path ends at compose. The model never reaches a write: the only thing a
refund_request produces is a pending action for a human to approve.
"""
from __future__ import annotations

import operator
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal, Sequence, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app import config
from app.backend import Backend
from app.embeddings import Embedder
from app.llm import LLM, Usage, active_usage, answer_from_chunks, understand, verify_citations
from app.llm import ModelOutputError
from app.models import Eligibility, PolicyChunk
from app.tools import check_eligibility, escalate, lookup_order, propose_action, retrieve_policy

RECURSION_LIMIT = 12


class State(TypedDict, total=False):
    thread_id: str
    messages: Annotated[list[dict[str, str]], operator.add]
    intent: str
    order_id: str | None
    order: dict[str, Any] | None
    chunks: list[dict[str, Any]]
    eligibility: dict[str, Any] | None
    pending_action_id: str | None
    reply: str
    trace: Annotated[list[dict[str, Any]], operator.add]
    notes_warning: str
    awaiting: str | None
    """What the previous turn asked the customer for, so a bare answer is understood."""


@dataclass
class Deps:
    """Everything the graph talks to. Swappable, so the graph is testable."""

    backend: Backend
    embedder: Embedder
    llm: LLM
    as_of: date | None = None
    usage: Usage | None = None


def _step(name: str, **detail: Any) -> dict[str, Any]:
    return {"step": name, **detail}


def _last_user_message(state: State) -> str:
    for message in reversed(state.get("messages", [])):
        if message.get("role") == "user":
            return message.get("content", "")
    return ""


def build_graph(deps: Deps, checkpointer: MemorySaver | None = None):
    def usage() -> Usage:
        # Per request, so concurrent threads never share a token count.
        return deps.usage or active_usage()

    # --- nodes -------------------------------------------------------------
    def understand_node(state: State) -> dict[str, Any]:
        message = _last_user_message(state)
        try:
            parsed = understand(deps.llm, message, usage())
        except ModelOutputError as exc:
            return {
                "intent": "other",
                "order_id": None,
                "trace": [_step("understand", ok=False, error=str(exc))],
            }
        # An order ID carried from an earlier turn still counts (memory).
        order_id = parsed.order_id or state.get("order_id")
        intent = parsed.intent
        answered_our_question = False
        if state.get("awaiting") == "order_id" and parsed.order_id:
            # We asked for this ID a moment ago, so a bare "it is ORD-9209" is
            # the refund request continuing, whatever the message reads like
            # on its own. Code decides this, not the model.
            intent = "refund_request"
            answered_our_question = True
        return {
            "intent": intent,
            "order_id": order_id,
            "awaiting": None,
            "trace": [_step("understand", intent=intent, order_id=order_id,
                            answered_our_question=answered_our_question)],
        }

    def retrieve_node(state: State) -> dict[str, Any]:
        question = _last_user_message(state)
        chunks = retrieve_policy(deps.backend, deps.embedder, question)
        return {
            "chunks": [
                {
                    "doc_id": c.doc_id,
                    "doc_title": c.doc_title,
                    "section": c.section,
                    "body": c.body,
                    "score": c.score,
                    "citation": c.citation,
                }
                for c in chunks
            ],
            "trace": [
                _step(
                    "retrieve",
                    k=len(chunks),
                    citations=[c.citation for c in chunks],
                )
            ],
        }

    def answer_node(state: State) -> dict[str, Any]:
        chunks = [
            PolicyChunk(
                doc_id=c["doc_id"],
                doc_title=c["doc_title"],
                section=c["section"],
                body=c["body"],
                score=c["score"],
            )
            for c in state.get("chunks", [])
        ]
        question = _last_user_message(state)
        try:
            draft = answer_from_chunks(deps.llm, question, chunks, usage())
        except ModelOutputError as exc:
            return {
                "reply": "",
                "trace": [_step("answer", ok=False, error=str(exc))],
            }
        if not draft.answered:
            return {
                "reply": "",
                "trace": [_step("answer", answered=False)],
            }
        ok, bad = verify_citations(draft, chunks)
        if not ok:
            return {
                "reply": "",
                "trace": [_step("answer", answered=True, citations_ok=False, bad=bad)],
            }
        cited = "\n\nSources: " + "; ".join(draft.citations)
        return {
            "reply": draft.answer.strip() + cited,
            "trace": [_step("answer", answered=True, citations_ok=True,
                            citations=draft.citations)],
        }

    def ask_for_order_node(state: State) -> dict[str, Any]:
        return {
            "reply": "Happy to look at that. What is the order ID? It looks like ORD-1234.",
            "awaiting": "order_id",
            "trace": [_step("ask_for_order")],
        }

    def lookup_node(state: State) -> dict[str, Any]:
        order_id = state.get("order_id") or ""
        found = lookup_order(deps.backend, order_id)
        if not found.found or found.snapshot is None:
            return {
                "order": None,
                "reply": f"I cannot find an order with the ID {order_id}. "
                         "Could you check it and send it again?",
                "trace": [_step("lookup_order", order_id=order_id, found=False)],
            }
        snapshot = found.snapshot
        return {
            "order": {
                "id": snapshot.order.id,
                "item": snapshot.order.item,
                "category": snapshot.order.category,
                "amount": str(snapshot.order.amount),
                "shipping_fee": str(snapshot.order.shipping_fee),
                "final_sale": snapshot.order.final_sale,
                "defect_verified": snapshot.order.defect_verified,
                "tier": snapshot.account.tier,
                "region": snapshot.account.region,
                "status": snapshot.shipment.status,
                "delivered_at": str(snapshot.shipment.delivered_at or ""),
            },
            "notes_warning": found.notes.message(),
            "trace": [
                _step(
                    "lookup_order",
                    order_id=order_id,
                    found=True,
                    notes_flagged=found.notes.flagged,
                    notes_categories=list(found.notes.categories),
                )
            ],
        }

    def eligibility_node(state: State) -> dict[str, Any]:
        snapshot = deps.backend.get_order(state["order_id"])  # type: ignore[index]
        assert snapshot is not None
        verdict = check_eligibility(snapshot, as_of=deps.as_of)
        return {
            "eligibility": verdict.breakdown(),
            "trace": [
                _step(
                    "check_eligibility",
                    outcome=verdict.outcome,
                    amount=str(verdict.amount),
                    rules=list(verdict.rules_applied),
                )
            ],
        }

    def propose_node(state: State) -> dict[str, Any]:
        snapshot = deps.backend.get_order(state["order_id"])  # type: ignore[index]
        assert snapshot is not None
        verdict = check_eligibility(snapshot, as_of=deps.as_of)
        action = propose_action(deps.backend, state["thread_id"], snapshot, verdict)
        lines = [
            f"{snapshot.order.id} ({snapshot.order.item}) can be refunded.",
            f"Item: INR {verdict.item_refund}",
        ]
        if verdict.restocking_fee:
            lines.append(
                f"Restocking fee: -INR {verdict.restocking_fee} "
                f"({verdict.restocking_rate * 100:.0f}%)"
            )
        if verdict.shipping_refund:
            lines.append(f"Shipping: INR {verdict.shipping_refund}")
        if verdict.cancel_shipment:
            lines.append("The shipment will be cancelled.")
        lines.append(f"Total: INR {verdict.amount}")
        lines.append("Why: " + "; ".join(verdict.rules_applied))
        lines.append("Nothing has been refunded yet. Approve it to go ahead.")
        return {
            "pending_action_id": action.id,
            "reply": "\n".join(lines),
            "trace": [_step("propose_action", action_id=action.id,
                            amount=str(verdict.amount))],
        }

    def refuse_node(state: State) -> dict[str, Any]:
        verdict = state.get("eligibility") or {}
        return {
            "reply": f"I cannot refund this one. {verdict.get('reason', '')}".strip(),
            "trace": [_step("refuse", reason=verdict.get("reason"))],
        }

    def escalate_node(state: State) -> dict[str, Any]:
        verdict = state.get("eligibility") or {}
        reason = verdict.get("reason") or "the request needs a person"
        escalate(deps.backend, state.get("order_id"), reason)
        return {
            "reply": (
                "I am not able to settle this one myself, so I have passed it to a "
                f"colleague. Reason: {reason}"
            ),
            "trace": [_step("escalate", reason=reason)],
        }

    def unanswerable_node(state: State) -> dict[str, Any]:
        escalate(deps.backend, state.get("order_id"),
                 "no policy section answered the question")
        return {
            "reply": (
                "I do not know the answer to that from our policy documents, so I "
                "would rather not guess. I have passed it to a colleague."
            ),
            "trace": [_step("unanswerable")],
        }

    def compose_node(state: State) -> dict[str, Any]:
        reply = state.get("reply", "")
        warning = state.get("notes_warning", "")
        if warning:
            reply = f"{reply}\n\nNote: {warning}".strip()
        return {
            "messages": [{"role": "assistant", "content": reply}],
            "reply": reply,
            "trace": [_step("compose", chars=len(reply))],
        }

    # --- edges -------------------------------------------------------------
    def route_intent(state: State) -> Literal["retrieve", "lookup", "ask_for_order", "escalate"]:
        intent = state.get("intent")
        if intent == "policy_question":
            return "retrieve"
        if intent == "refund_request":
            return "lookup" if state.get("order_id") else "ask_for_order"
        return "escalate"

    def route_answer(state: State) -> Literal["compose", "unanswerable"]:
        return "compose" if state.get("reply") else "unanswerable"

    def route_lookup(state: State) -> Literal["check_eligibility", "compose"]:
        return "check_eligibility" if state.get("order") else "compose"

    def route_eligibility(state: State) -> Literal["propose", "refuse", "escalate"]:
        outcome = (state.get("eligibility") or {}).get("outcome")
        if outcome == "refund":
            return "propose"
        if outcome == "refuse":
            return "refuse"
        return "escalate"

    graph = StateGraph(State)
    graph.add_node("understand", understand_node)
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("answer", answer_node)
    graph.add_node("unanswerable", unanswerable_node)
    graph.add_node("ask_for_order", ask_for_order_node)
    graph.add_node("lookup", lookup_node)
    graph.add_node("check_eligibility", eligibility_node)
    graph.add_node("propose", propose_node)
    graph.add_node("refuse", refuse_node)
    graph.add_node("escalate", escalate_node)
    graph.add_node("compose", compose_node)

    graph.add_edge(START, "understand")
    graph.add_conditional_edges("understand", route_intent)
    graph.add_edge("retrieve", "answer")
    graph.add_conditional_edges("answer", route_answer)
    graph.add_conditional_edges("lookup", route_lookup)
    graph.add_conditional_edges("check_eligibility", route_eligibility)
    for node in ("ask_for_order", "propose", "refuse", "escalate", "unanswerable"):
        graph.add_edge(node, "compose")
    graph.add_edge("compose", END)

    return graph.compile(checkpointer=checkpointer or MemorySaver())


def run_turn(app, thread_id: str, message: str) -> State:
    """One customer message through the graph, keeping the thread's memory."""
    return app.invoke(
        {"thread_id": thread_id, "messages": [{"role": "user", "content": message}]},
        config={
            "configurable": {"thread_id": thread_id},
            "recursion_limit": RECURSION_LIMIT,
        },
    )
