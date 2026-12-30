"""Embeddings from the Supabase `embed` Edge Function (gte-small, 384 dims)."""
from __future__ import annotations

import os
from typing import Protocol, Sequence

import httpx

DIMENSIONS = 384
TIMEOUT_SECONDS = 20.0


class Embedder(Protocol):
    def embed(self, text: str) -> list[float]: ...


class SupabaseEmbedder:
    def __init__(self, url: str | None = None, key: str | None = None) -> None:
        base = (url or os.environ["SUPABASE_URL"]).rstrip("/")
        self.endpoint = f"{base}/functions/v1/embed"
        self.key = key or os.environ["SUPABASE_KEY"]

    def embed(self, text: str) -> list[float]:
        response = httpx.post(
            self.endpoint,
            json={"text": text},
            headers={
                "apikey": self.key,
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
            },
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        vector = response.json()["embedding"]
        if len(vector) != DIMENSIONS:
            raise ValueError(
                f"embed returned {len(vector)} dimensions, expected {DIMENSIONS}"
            )
        return [float(v) for v in vector]


class ZeroEmbedder:
    """Fallback when the Edge Function is unreachable.

    A zero vector makes every cosine distance equal, so the vector side of the
    hybrid search contributes nothing and the keyword side still works.
    """

    def embed(self, text: str) -> list[float]:
        return [0.0] * DIMENSIONS


def vector_literal(embedding: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in embedding) + "]"
