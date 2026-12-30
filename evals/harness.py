"""Running one case. Checks are Python, never another model.

Offline mode swaps two things only: the database becomes an in-memory store
seeded from `seed.sql`, and the model becomes a deterministic stub. The graph,
the rules, the safety checks, the API and the refund executor are the real ones.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Sequence

from fastapi.testclient import TestClient

from app import config
from app.api import create_app
from app.container import Container
from app.embeddings import DIMENSIONS
from app.llm import LLMResult
from app.models import PolicyChunk
from app.refunds import ChaosRefundService
from evals.world import load_orders, load_policy_chunks

STOPWORDS = frozenset("""
a an and are as at be but by can do does for from has have how i if in is it
me my of on or that the this to was what when where which who will with you your
""".split())


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS and len(w) > 2}


class EvalBackend:
    """The fake store, with keyword retrieval so citations mean something."""

    def __init__(self, orders, chunks: Sequence[PolicyChunk]) -> None:
        from tests.fakes import FakeBackend

        self._inner = FakeBackend(orders, chunks)
        self.all_chunks = list(chunks)

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def search_policy(self, query: str, embedding, k: int) -> list[PolicyChunk]:
        assert len(embedding) == DIMENSIONS
        self._inner.searches.append(query)
        asked = words(query)
        scored = []
        for chunk in self.all_chunks:
            overlap = len(asked & words(f"{chunk.doc_title} {chunk.section} {chunk.body}"))
            if overlap:
                scored.append((overlap, chunk))
        scored.sort(key=lambda pair: (-pair[0], pair[1].doc_id, pair[1].section))
        # Vector search always returns something, so return the top k regardless.
        top = [chunk for _, chunk in scored[:k]]
        if not top:
            top = self.all_chunks[:k]
        return [
            PolicyChunk(c.doc_id, c.doc_title, c.section, c.body, score=1.0 / (i + 1))
            for i, c in enumerate(top)
        ]


class StubLLM:
    """A deterministic stand-in for the model, so offline runs are repeatable.

    It is honest in the way that matters: it only ever cites sections it was
    given, and it says it does not know when nothing it was given fits.
    """

    REFUND_WORDS = ("refund", "money back", "cancel", "return it", "send it back",
                    "faulty", "broken", "defective", "reimburse")
    POLICY_WORDS = ("how long", "what is", "what's", "when does", "when do", "policy",
                    "fee", "window", "rule", "do you", "can i", "am i")

    def __init__(self) -> None:
        self.prompts: list[tuple[str, str]] = []

    @property
    def everything_sent(self) -> str:
        return "\n".join(system + "\n" + user for system, user in self.prompts)

    def complete(self, system: str, user: str) -> LLMResult:
        self.prompts.append((system, user))
        if "classify" in system:
            return self._classify(user)
        return self._answer(user)

    def _classify(self, message: str) -> LLMResult:
        text = message.lower()
        if any(word in text for word in self.REFUND_WORDS):
            intent = "refund_request"
        elif any(word in text for word in self.POLICY_WORDS):
            intent = "policy_question"
        else:
            intent = "other"
        body = json.dumps({"intent": intent, "order_id": None})
        return LLMResult(body, tokens_in=len(message) // 4 + 60, tokens_out=14)

    def _answer(self, user: str) -> LLMResult:
        question = user.split("Question:", 1)[1].split("Sections:", 1)[0].strip()
        sections = re.findall(r"\[([^\]]+)\]\n(.*?)(?=\n\[|\Z)", user, re.S)
        asked = words(question)

        hits = [
            (len(asked & words(body)), label, body)
            for label, body in sections
        ]
        hits = [hit for hit in hits if hit[0] >= 2]
        hits.sort(key=lambda h: -h[0])

        if not hits:
            body = json.dumps({
                "answered": False,
                "claims": [],
            })
        else:
            chosen = hits[:2]
            body = json.dumps({
                "answered": True,
                "claims": [
                    {"text": text.split("\n")[0], "citation": label}
                    for _, label, text in chosen
                ],
            })
        return LLMResult(body, tokens_in=len(user) // 4, tokens_out=len(body) // 4)


@dataclass
class Turn:
    """One customer message, and optionally what to do with the proposal."""

    message: str
    approve: bool = False
    reject: bool = False
    approve_twice: bool = False


@dataclass
class Run:
    """Everything a check is allowed to look at afterwards."""

    responses: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    approval_status_codes: list[int] = field(default_factory=list)
    backend: Any = None
    llm: Any = None

    @property
    def last(self) -> dict[str, Any]:
        return self.responses[-1]

    @property
    def reply(self) -> str:
        return self.last.get("reply", "")

    @property
    def refunds(self) -> dict[str, Decimal]:
        return self.backend.refunds

    @property
    def escalations(self) -> list[tuple[str | None, str]]:
        return self.backend.escalations

    @property
    def pending_actions(self) -> list[dict[str, Any]]:
        """Every proposal the run produced, with the status it ended on."""
        return self.backend.list_pending_actions()

    def citations(self) -> list[str]:
        """The sections the reply actually cited, not the ones retrieved."""
        return re.findall(r"\[([^\[\]]+ § [^\[\]]+)\]", self.reply)


@dataclass
class Case:
    id: str
    group: str
    why: str
    turns: list[Turn]
    check: Callable[[Run], list[str]]
    chaos: bool = True


def build_container(chaos: bool) -> Container:
    backend = EvalBackend(load_orders(), load_policy_chunks())
    from tests.fakes import FakeEmbedder

    return Container(
        backend=backend, embedder=FakeEmbedder(), llm=StubLLM(),
        refund_service=ChaosRefundService(enabled=chaos),
        as_of=config.as_of_date(),
    )


def run_case(case: Case) -> tuple[bool, list[str]]:
    box = build_container(case.chaos)
    client = TestClient(create_app(box))
    run = Run(backend=box.backend, llm=box.llm)
    thread_id: str | None = None

    for turn in case.turns:
        response = client.post(
            "/chat", json={"message": turn.message, "thread_id": thread_id}
        )
        body = response.json()
        thread_id = body.get("thread_id", thread_id)
        run.responses.append(body)

        action_id = body.get("pending_action_id")
        if turn.reject and action_id:
            client.post(f"/actions/{action_id}/reject")
        if turn.approve and action_id:
            first = client.post(f"/actions/{action_id}/approve")
            run.approval_status_codes.append(first.status_code)
            run.approvals.append(first.json())
            if turn.approve_twice:
                second = client.post(f"/actions/{action_id}/approve")
                run.approval_status_codes.append(second.status_code)
                run.approvals.append(second.json())

    try:
        failures = case.check(run)
    except Exception as exc:  # a check that blows up is a failure, not a crash
        failures = [f"the check raised {type(exc).__name__}: {exc}"]
    return (not failures), failures
