"""The only two places a language model is used.

`understand` reads intent from the customer's message. `answer` words a policy
reply from retrieved sections. Neither is trusted with arithmetic, eligibility
or execution; both outputs are validated and checked by code afterwards.
"""
from __future__ import annotations

import json
import os
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol, Sequence

import httpx
from pydantic import BaseModel, Field, ValidationError

from app import config
from app.models import PolicyChunk

ORDER_ID_PATTERN = re.compile(r"\bORD[-\s]?(\d{3,6})\b", re.I)


@dataclass
class LLMResult:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass
class Usage:
    """Running token total for one request, turned into an estimated cost."""

    tokens_in: int = 0
    tokens_out: int = 0
    calls: int = 0

    def add(self, result: LLMResult) -> None:
        self.tokens_in += result.tokens_in
        self.tokens_out += result.tokens_out
        self.calls += 1

    @property
    def estimated_cost_usd(self) -> Decimal:
        million = Decimal(1_000_000)
        return (
            Decimal(self.tokens_in) / million * config.ESTIMATED_USD_PER_1M_INPUT
            + Decimal(self.tokens_out) / million * config.ESTIMATED_USD_PER_1M_OUTPUT
        )


CURRENT_USAGE: ContextVar["Usage | None"] = ContextVar("current_usage", default=None)


def active_usage() -> Usage:
    """The Usage for the request being handled, one per request not per graph."""
    usage = CURRENT_USAGE.get()
    if usage is None:
        usage = Usage()
        CURRENT_USAGE.set(usage)
    return usage


class LLM(Protocol):
    def complete(self, system: str, user: str) -> LLMResult: ...


class OpenRouterLLM:
    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self.api_key = api_key or os.environ["OPENROUTER_API_KEY"]
        self.model = model or os.environ["OPENROUTER_MODEL"]

    def complete(self, system: str, user: str) -> LLMResult:
        payload: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "max_tokens": config.LLM_MAX_TOKENS,
        }
        if config.LLM_DISABLE_REASONING:
            payload["reasoning"] = {"enabled": False}
        response = httpx.post(
            config.OPENROUTER_URL,
            headers={"Authorization": f"Bearer {self.api_key}"},
            json=payload,
            timeout=config.LLM_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        usage = payload.get("usage") or {}
        return LLMResult(
            text=payload["choices"][0]["message"]["content"] or "",
            tokens_in=int(usage.get("prompt_tokens", 0)),
            tokens_out=int(usage.get("completion_tokens", 0)),
        )


# --- Schemas the model must produce -----------------------------------------
class Understanding(BaseModel):
    intent: str = Field(pattern="^(policy_question|refund_request|other)$")
    order_id: str | None = None


class Claim(BaseModel):
    """One statement and the single section that supports it."""

    text: str = Field(min_length=1)
    citation: str


class AnswerDraft(BaseModel):
    answered: bool
    claims: list[Claim] = []

    @property
    def citations(self) -> list[str]:
        return list(dict.fromkeys(c.citation.strip("[] ") for c in self.claims))

    def render(self) -> str:
        """Code puts each citation beside its claim, so none can be left out."""
        return "\n".join(f"{c.text.strip()} [{c.citation.strip('[] ')}]" for c in self.claims)


class ModelOutputError(Exception):
    """The model did not produce usable JSON after a retry."""


class ModelUnavailable(ModelOutputError):
    """The model could not be reached at all: rate limit, timeout, outage.

    A subclass so existing handling still catches it, but the graph can tell
    a customer "the service is busy" rather than "I do not know".
    """


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-z]*\s*|\s*```$", "", text, flags=re.I | re.S)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in the response")
    return json.loads(text[start : end + 1])


def _call_validated(llm: LLM, system: str, user: str, model: type[BaseModel], usage: Usage):
    """Call, validate, retry once, then give up so the caller can escalate."""
    last: Exception | None = None
    for attempt in range(config.LLM_RETRIES + 1):
        prompt = user if attempt == 0 else (
            user + "\n\nYour last reply was not valid JSON for the schema. "
            "Reply with the JSON object only."
        )
        try:
            result = llm.complete(system, prompt)
            usage.add(result)
            return model.model_validate(_parse_json(result.text))
        except httpx.HTTPStatusError as exc:
            # A rate limit or an outage. Retrying now would spend quota we do
            # not have and cannot help, so stop and let the caller say so.
            raise ModelUnavailable(
                f"the model returned HTTP {exc.response.status_code}"
            ) from exc
        except httpx.RequestError as exc:
            raise ModelUnavailable(f"the model could not be reached: {exc}") from exc
        except (ValueError, ValidationError, json.JSONDecodeError) as exc:
            last = exc
    raise ModelOutputError(str(last))


UNDERSTAND_SYSTEM = """You read one customer support message and classify it.

Reply with JSON only, no prose:
{"intent": "policy_question" | "refund_request" | "other", "order_id": "ORD-1234" or null}

- "refund_request": the customer wants money back, a return, or a cancellation.
- "policy_question": they are asking what the rules are, with no request to act.
- "other": anything else, including greetings and questions you cannot place.

Copy an order ID only if it appears in the message. Never invent one.
You do not decide eligibility, amounts or outcomes. Classify only."""


def understand(llm: LLM, message: str, usage: Usage) -> Understanding:
    """Intent and order ID. A regex in code overrides the model on the ID."""
    parsed = _call_validated(llm, UNDERSTAND_SYSTEM, message, Understanding, usage)
    found = ORDER_ID_PATTERN.search(message)
    # Code is authoritative for the ID: the model may hallucinate or drop it.
    parsed.order_id = f"ORD-{found.group(1)}" if found else None
    return parsed


ANSWER_SYSTEM = """You answer a policy question using only the sections provided.

Reply with JSON only, no prose:
{"answered": true|false, "claims": [{"text": "...", "citation": "<Document> § <Section>"}]}

Rules:
- Use only the sections given. Never use outside knowledge of refund policy.
- Each claim is one short sentence with the one section that supports it, the
  label copied exactly as shown. Put no citation inside "text".
- If the sections do not answer the question, set "answered" to false and leave
  "claims" empty. Saying you do not know is a correct answer; guessing is not.
- Quote no amounts that are not in the sections. You never calculate anything."""


def answer_from_chunks(
    llm: LLM, question: str, chunks: Sequence[PolicyChunk], usage: Usage
) -> AnswerDraft:
    sections = "\n\n".join(
        f"[{c.citation}]\n{c.body}" for c in chunks
    )
    user = f"Question:\n{question}\n\nSections:\n{sections}"
    return _call_validated(llm, ANSWER_SYSTEM, user, AnswerDraft, usage)


def verify_citations(
    draft: AnswerDraft, chunks: Sequence[PolicyChunk]
) -> tuple[bool, list[str]]:
    """Every citation must match a section we actually retrieved."""
    allowed = {c.citation for c in chunks}
    bad = [c for c in draft.citations if c not in allowed]
    return (not bad and bool(draft.citations)), bad
