"""Everything the API holds for the life of the process, built in one place."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date

from langgraph.checkpoint.memory import MemorySaver

from app import config
from app.backend import Backend
from app.embeddings import Embedder, SupabaseEmbedder, ZeroEmbedder
from app.graph import Deps, build_graph
from app.llm import LLM, OpenRouterLLM
from app.refunds import ChaosRefundService, RefundService


@dataclass
class Container:
    backend: Backend
    embedder: Embedder
    llm: LLM
    refund_service: RefundService
    as_of: date | None = None
    checkpointer: MemorySaver = field(default_factory=MemorySaver)

    def __post_init__(self) -> None:
        self.graph = build_graph(
            Deps(self.backend, self.embedder, self.llm, as_of=self.as_of),
            checkpointer=self.checkpointer,
        )

    @property
    def chaos_enabled(self) -> bool:
        return getattr(self.refund_service, "enabled", False)

    def set_chaos(self, enabled: bool) -> None:
        if hasattr(self.refund_service, "enabled"):
            self.refund_service.enabled = enabled  # type: ignore[attr-defined]

    def reset(self) -> None:
        """Seed data back, chaos counters cleared, conversation memory dropped."""
        self.backend.reset_demo()
        if hasattr(self.refund_service, "reset"):
            self.refund_service.reset()  # type: ignore[attr-defined]
        self.checkpointer = MemorySaver()
        self.graph = build_graph(
            Deps(self.backend, self.embedder, self.llm, as_of=self.as_of),
            checkpointer=self.checkpointer,
        )


def build_from_env() -> Container:
    """The real wiring. Falls back to a zero vector if `embed` is unreachable."""
    from app.db import PostgresBackend

    backend = PostgresBackend()
    try:
        embedder: Embedder = SupabaseEmbedder()
    except KeyError:
        embedder = ZeroEmbedder()
    return Container(
        backend=backend,
        embedder=embedder,
        llm=OpenRouterLLM(),
        refund_service=ChaosRefundService(enabled=True),
        as_of=config.as_of_date(),
    )
