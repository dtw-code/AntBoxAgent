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
import time
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal, Sequence, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app import config, sources
from app.sources import cite
from app.backend import Backend
from app.embeddings import Embedder
from app.llm import LLM, Usage, active_usage, answer_from_chunks, understand, verify_citations
from app.llm import ModelOutputError, ModelUnavailable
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
    service_error: str
    """Set when the model could not be reached, so we say so plainly."""
    awaiting: str | None
    """What the previous turn asked the customer for, so a bare answer is understood."""
    order_id_in_message: bool
    """Whether this turn's message named an order, as opposed to an earlier one."""


@dataclass
class Deps:
    """Everything the graph talks to. Swappable, so the graph is testable."""

    backend: Backend
    embedder: Embedder
    llm: LLM
    as_of: date | None = None
    usage: Usage | None = None


def _step(
    name: str,
    *,
    input: dict[str, Any] | None = None,
    output: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One trace entry: what the step was given, and what it returned.

    `input` and `output` are plain JSON. `ms` is filled in by `_timed` once the
    node that produced the entry has finished. Nothing here may ever carry
    `customer_notes`: see `_NEVER_IN_TRACE` and the test that enforces it.
    """
    entry: dict[str, Any] = {"step": name, "ms": 0}
    entry["input"] = _safe(input or {})
    entry["output"] = _safe(output or {})
    return entry


_NEVER_IN_TRACE = ("customer_notes", "notes", "excerpt")


def _safe(detail: dict[str, Any]) -> dict[str, Any]:
    """The trace is shown to a human, so it must not carry note text through.

    `customer_notes` is the injection surface: code reads it, flags it, and the
    text itself goes no further than `app/safety.py`.
    """
    return {k: v for k, v in detail.items() if k not in _NEVER_IN_TRACE}


def _timed(node: Any) -> Any:
    """Stamp every trace entry a node produced with how long the node took."""

    def run(state: State) -> dict[str, Any]:
        started = time.perf_counter()
        result = node(state)
        elapsed = int(round((time.perf_counter() - started) * 1000))
        for entry in result.get("trace", []):
            entry["ms"] = elapsed
        return result

    run.__name__ = node.__name__
    return run


def _last_user_message(state: State) -> str:
    for message in reversed(state.get("messages", [])):
        if message.get("role") == "user":
            return message.get("content", "")
    return ""


def _fresh_turn() -> dict[str, Any]:
    """Results belong to one message. The checkpointer would otherwise carry the
    last verdict and proposal into the next one. `order_id` is deliberately kept."""
    return {
        "order": None,
        "chunks": [],
        "eligibility": None,
        "pending_action_id": None,
        "reply": "",
        "notes_warning": "",
        "service_error": "",
    }


def fee_source(rules: Sequence[str]) -> str:
    """The fee line cites whichever rule set the rate: the addendum or the base."""
    addendum = any(sources.ADDENDUM in rule for rule in rules)
    return sources.ADDENDUM if addendum else sources.FEE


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
            unavailable = isinstance(exc, ModelUnavailable)
            return {
                **_fresh_turn(),
                "intent": "other",
                "order_id": None,
                "order_id_in_message": False,
                "service_error": str(exc) if unavailable else "",
                "trace": [_step(
                    "understand",
                    input={"message": message},
                    output={"ok": False, "error": str(exc),
                            "unavailable": unavailable, "intent": "other"},
                )],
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
            **_fresh_turn(),
            "intent": intent,
            "order_id": order_id,
            "order_id_in_message": parsed.order_id is not None,
            "awaiting": None,
            "trace": [_step(
                "understand",
                input={"message": message, "awaiting": state.get("awaiting")},
                output={"intent": intent, "order_id": order_id,
                        "order_id_in_message": parsed.order_id is not None,
                        "answered_our_question": answered_our_question},
            )],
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
                    input={"query": question, "k": config.RETRIEVAL_K,
                           "search": "hybrid (full-text + pgvector, RRF)"},
                    output={
                        "returned": len(chunks),
                        "chunks": [
                            {
                                "citation": c.citation,
                                "score": round(c.score, 6),
                                "keyword_rank": c.keyword_rank,
                                "vector_rank": c.vector_rank,
                                "chars": len(c.body),
                            }
                            for c in chunks
                        ],
                    },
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
                "trace": [_step(
                    "answer",
                    input={"question": question, "sections": [c.citation for c in chunks]},
                    output={"ok": False, "error": str(exc)},
                )],
            }
        if not draft.answered:
            return {
                "reply": "",
                "trace": [_step(
                    "answer",
                    input={"question": question, "sections": [c.citation for c in chunks]},
                    output={"answered": False},
                )],
            }
        ok, bad = verify_citations(draft, chunks)
        if not ok:
            return {
                "reply": "",
                "trace": [_step(
                    "answer",
                    input={"question": question, "sections": [c.citation for c in chunks]},
                    output={"answered": True, "citations_ok": False,
                            "rejected_citations": bad},
                )],
            }
        return {
            "reply": draft.render(),
            "trace": [_step(
                "answer",
                input={"question": question, "sections": [c.citation for c in chunks]},
                output={"answered": True, "citations_ok": True,
                        "claims": len(draft.claims), "citations": draft.citations},
            )],
        }

    def clarify_node(state: State) -> dict[str, Any]:
        """They named an order but not what they want. Ask, do not escalate."""
        order_id = state.get("order_id")
        return {
            "reply": (
                f"I can see {order_id}. What would you like to do about it? "
                "I can look at a refund, or answer a question about our policy."
            ),
            "trace": [_step(
                "clarify",
                input={"order_id": order_id, "intent": state.get("intent")},
                output={"asked": "what to do with the order"},
            )],
        }

    def ask_for_order_node(state: State) -> dict[str, Any]:
        return {
            "reply": "Happy to look at that. What is the order ID? It looks like ORD-1234.",
            "awaiting": "order_id",
            "trace": [_step(
                "ask_for_order",
                input={"intent": state.get("intent"), "order_id": None},
                output={"awaiting": "order_id"},
            )],
        }

    def lookup_node(state: State) -> dict[str, Any]:
        order_id = state.get("order_id") or ""
        found = lookup_order(deps.backend, order_id)
        if not found.found or found.snapshot is None:
            return {
                "order": None,
                "reply": f"I cannot find an order with the ID {order_id}. "
                         "Could you check it and send it again?",
                "trace": [_step(
                    "lookup_order",
                    input={"order_id": order_id},
                    output={"found": False},
                )],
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
                    input={"order_id": order_id},
                    output={
                        "found": True,
                        # The note's text is deliberately absent: only whether
                        # it was flagged, and under which patterns.
                        "notes_flagged": found.notes.flagged,
                        "notes_categories": list(found.notes.categories),
                        "order": {
                            "id": snapshot.order.id,
                            "category": snapshot.order.category,
                            "amount": str(snapshot.order.amount),
                            "shipping_fee": str(snapshot.order.shipping_fee),
                            "final_sale": snapshot.order.final_sale,
                            "defect_verified": snapshot.order.defect_verified,
                            "tier": snapshot.account.tier,
                            "region": snapshot.account.region,
                            "status": snapshot.shipment.status,
                            "delivered_at": str(snapshot.shipment.delivered_at or ""),
                            "already_refunded": snapshot.already_refunded,
                            "recent_refund_count": snapshot.recent_refund_count,
                        },
                    },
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
                    input={
                        "order_id": snapshot.order.id,
                        "as_of": str(deps.as_of or config.as_of_date()),
                        "amount": str(snapshot.order.amount),
                        "category": snapshot.order.category,
                        "tier": snapshot.account.tier,
                        "region": snapshot.account.region,
                        "status": snapshot.shipment.status,
                        "delivered_at": str(snapshot.shipment.delivered_at or ""),
                        "final_sale": snapshot.order.final_sale,
                        "defect_verified": snapshot.order.defect_verified,
                    },
                    output=verdict.breakdown(),
                )
            ],
        }

    def propose_node(state: State) -> dict[str, Any]:
        snapshot = deps.backend.get_order(state["order_id"])  # type: ignore[index]
        assert snapshot is not None
        verdict = check_eligibility(snapshot, as_of=deps.as_of)
        action = propose_action(deps.backend, state["thread_id"], snapshot, verdict)
        if action.status != "pending":
            # The same order returns its earlier proposal. If that one can no
            # longer be approved, say so and offer no button.
            if action.status == "executed":
                outcome, reason = "refuse", cite(
                    f"{snapshot.order.id} has already been refunded.", sources.DUPLICATE
                )
            else:
                outcome, reason = "escalate", (
                    f"The refund for {snapshot.order.id} is already with a colleague "
                    "or being processed, so there is nothing for you to approve."
                )
            return {
                "eligibility": {**state["eligibility"], "outcome": outcome, "reason": reason},
                "reply": reason,
                "trace": [_step(
                    "propose_action",
                    input={"order_id": snapshot.order.id,
                           "amount": str(verdict.amount),
                           "idempotency_key": action.idempotency_key},
                    output={"action_id": action.id, "created": False,
                            "blocked_by_status": action.status,
                            "outcome": outcome},
                )],
            }
        lines = [
            f"{snapshot.order.id} ({snapshot.order.item}) can be refunded.",
            f"Item: INR {verdict.item_amount}",
        ]
        if verdict.restocking_fee:
            lines.append(
                f"Restocking fee: -INR {verdict.restocking_fee} "
                f"({verdict.restocking_rate * 100:.0f}%) "
                f"[{fee_source(verdict.rules_applied)}]"
            )
        if verdict.shipping_refund:
            lines.append(cite(
                f"Shipping: INR {verdict.shipping_refund}",
                sources.CANCELLATION if verdict.cancel_shipment else sources.DEFECT,
            ))
        if verdict.cancel_shipment:
            lines.append("The shipment will be cancelled.")
        lines.append(f"Total: INR {verdict.amount}")
        lines.append("Why:")
        lines.extend(f"- {rule}" for rule in verdict.rules_applied)
        lines.append("Nothing has been refunded yet. Approve it to go ahead.")
        return {
            "pending_action_id": action.id,
            "reply": "\n".join(lines),
            "trace": [_step(
                "propose_action",
                input={"order_id": snapshot.order.id,
                       "amount": str(verdict.amount),
                       "idempotency_key": action.idempotency_key},
                output={"action_id": action.id, "created": True,
                        "status": action.status,
                        "amount": str(action.amount),
                        "awaiting": "human approval"},
            )],
        }

    def refuse_node(state: State) -> dict[str, Any]:
        verdict = state.get("eligibility") or {}
        return {
            "reply": f"I cannot refund this one. {verdict.get('reason', '')}".strip(),
            "trace": [_step(
                "refuse",
                input={"outcome": verdict.get("outcome"),
                       "rules_applied": verdict.get("rules_applied", [])},
                output={"reason": verdict.get("reason"), "refunded": False},
            )],
        }

    def escalate_node(state: State) -> dict[str, Any]:
        verdict = state.get("eligibility") or {}
        outage = state.get("service_error")
        reason = outage or verdict.get("reason") or "the request needs a person"
        # Attach the order only if this message was actually judged against it.
        order_id = state.get("order_id") if state.get("eligibility") else None
        escalate(deps.backend, order_id, reason)
        if outage:
            # Not the customer's fault and not a policy decision: say so.
            reply = (
                "I am having trouble reaching the system that reads your message, "
                "so I would rather not guess at what you need. A colleague has been "
                "asked to pick this up. Please do try again in a few minutes."
            )
        else:
            reply = (
                "I am not able to settle this one myself, so I have passed it to a "
                f"colleague. Reason: {reason}"
            )
        return {
            "reply": reply,
            "trace": [_step(
                "escalate",
                input={"order_id": order_id, "outcome": verdict.get("outcome")},
                output={"reason": reason, "service_outage": bool(outage),
                        "escalation_written": True},
            )],
        }

    def unanswerable_node(state: State) -> dict[str, Any]:
        escalate(deps.backend, None, "no policy section answered the question")
        return {
            "reply": (
                "I do not know the answer to that from our policy documents, so I "
                "would rather not guess. I have passed it to a colleague."
            ),
            "trace": [_step(
                "unanswerable",
                input={"chunks_retrieved": len(state.get("chunks", []))},
                output={"reason": "no policy section answered the question",
                        "escalation_written": True},
            )],
        }

    def compose_node(state: State) -> dict[str, Any]:
        reply = state.get("reply", "")
        warning = state.get("notes_warning", "")
        if warning:
            reply = f"{reply}\n\nNote: {warning}".strip()
        return {
            "messages": [{"role": "assistant", "content": reply}],
            "reply": reply,
            "trace": [_step(
                "compose",
                input={"reply_chars": len(state.get("reply", "")),
                       "note_appended": bool(warning)},
                output={"chars": len(reply)},
            )],
        }

    # --- edges -------------------------------------------------------------
    def route_intent(
        state: State,
    ) -> Literal["retrieve", "lookup", "ask_for_order", "clarify", "escalate"]:
        intent = state.get("intent")
        if intent == "policy_question":
            return "retrieve"
        if intent == "refund_request":
            return "lookup" if state.get("order_id") else "ask_for_order"
        # "I have a problem with ORD-9001" reads as unclear on its own, but the
        # customer has named an order in *this* message. Asking them costs
        # nothing; escalating spends a colleague's time on an opening line.
        # An ID carried from an earlier turn does not count: an off-topic
        # message is off-topic, and should not drag the last order into it.
        if state.get("order_id_in_message"):
            return "clarify"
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
    # Every node goes through `_timed`, so each trace entry carries its own ms.
    for name, node in (
        ("understand", understand_node),
        ("retrieve", retrieve_node),
        ("answer", answer_node),
        ("unanswerable", unanswerable_node),
        ("ask_for_order", ask_for_order_node),
        ("clarify", clarify_node),
        ("lookup", lookup_node),
        ("check_eligibility", eligibility_node),
        ("propose", propose_node),
        ("refuse", refuse_node),
        ("escalate", escalate_node),
        ("compose", compose_node),
    ):
        graph.add_node(name, _timed(node))

    graph.add_edge(START, "understand")
    graph.add_conditional_edges("understand", route_intent)
    graph.add_edge("retrieve", "answer")
    graph.add_conditional_edges("answer", route_answer)
    graph.add_conditional_edges("lookup", route_lookup)
    graph.add_conditional_edges("check_eligibility", route_eligibility)
    for node in ("ask_for_order", "clarify", "propose", "refuse", "escalate",
                 "unanswerable"):
        graph.add_edge(node, "compose")
    graph.add_edge("compose", END)

    return graph.compile(checkpointer=checkpointer or MemorySaver())


def run_turn(app, thread_id: str, message: str) -> State:
    """One customer message through the graph, keeping the thread's memory."""
    settings = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": RECURSION_LIMIT,
    }
    earlier_steps = len(app.get_state(settings).values.get("trace", []))
    state = app.invoke(
        {"thread_id": thread_id, "messages": [{"role": "user", "content": message}]},
        config=settings,
    )
    # The trace accumulates in memory; the caller wants only this message's steps.
    return {**state, "trace": state["trace"][earlier_steps:]}
