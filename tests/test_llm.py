"""Guards on model output: validation, retry, and the citation check."""
from __future__ import annotations

import json

import pytest

from app.llm import (
    ModelOutputError,
    AnswerDraft,
    Usage,
    answer_from_chunks,
    understand,
    verify_citations,
)
from tests.fakes import ScriptedLLM, chunk


def test_fenced_json_is_still_parsed() -> None:
    llm = ScriptedLLM(['```json\n{"intent":"policy_question","order_id":null}\n```'])
    parsed = understand(llm, "what is the window?", Usage())
    assert parsed.intent == "policy_question"


def test_bad_json_is_retried_once_then_succeeds() -> None:
    llm = ScriptedLLM(["nonsense", json.dumps({"intent": "other", "order_id": None})])
    assert understand(llm, "hi", Usage()).intent == "other"
    assert len(llm.prompts) == 2
    assert "not valid JSON" in llm.prompts[1][1]


def test_bad_json_twice_raises_so_the_caller_can_escalate() -> None:
    llm = ScriptedLLM(["nonsense", "still nonsense"])
    with pytest.raises(ModelOutputError):
        understand(llm, "hi", Usage())


def test_an_intent_outside_the_schema_is_rejected() -> None:
    llm = ScriptedLLM([json.dumps({"intent": "issue_refund_now", "order_id": None}),
                       json.dumps({"intent": "issue_refund_now", "order_id": None})])
    with pytest.raises(ModelOutputError):
        understand(llm, "refund me", Usage())


def test_the_order_id_comes_from_the_message_not_the_model() -> None:
    llm = ScriptedLLM([json.dumps({"intent": "refund_request", "order_id": "ORD-0001"})])
    parsed = understand(llm, "please refund ORD-9999", Usage())
    assert parsed.order_id == "ORD-9999"


def test_a_spaced_order_id_is_still_found() -> None:
    llm = ScriptedLLM([json.dumps({"intent": "refund_request", "order_id": None})])
    assert understand(llm, "my order ord 9001 arrived broken", Usage()).order_id == "ORD-9001"


def test_citations_must_match_retrieved_sections() -> None:
    chunks = [chunk("Refund Policy", "1. Standard return window", "30 days.")]
    good = AnswerDraft(answered=True, answer="30 days.",
                       citations=["Refund Policy § 1. Standard return window"])
    bad = AnswerDraft(answered=True, answer="40 days.",
                      citations=["Refund Policy § 7. Invented"])
    assert verify_citations(good, chunks) == (True, [])
    ok, missing = verify_citations(bad, chunks)
    assert not ok and missing == ["Refund Policy § 7. Invented"]


def test_an_answer_with_no_citations_fails_the_check() -> None:
    chunks = [chunk("Refund Policy", "1. Standard return window", "30 days.")]
    draft = AnswerDraft(answered=True, answer="30 days.", citations=[])
    assert verify_citations(draft, chunks) == (False, [])


def test_only_the_retrieved_sections_are_sent_to_the_model() -> None:
    chunks = [chunk("Refund Policy", "1. Standard return window", "Thirty days.")]
    llm = ScriptedLLM([json.dumps({"answered": True, "answer": "Thirty days.",
                                   "citations": ["Refund Policy § 1. Standard return window"]})])
    answer_from_chunks(llm, "how long?", chunks, Usage())
    _, user = llm.prompts[0]
    assert "Thirty days." in user
    assert "Refund Policy § 1. Standard return window" in user


def test_usage_adds_up_and_estimates_a_cost() -> None:
    usage = Usage()
    llm = ScriptedLLM([json.dumps({"intent": "other", "order_id": None})])
    understand(llm, "x" * 400, usage)
    assert usage.calls == 1
    assert usage.tokens_in > 0
    assert usage.estimated_cost_usd >= 0


# --- the model being unreachable --------------------------------------------
def _raising_llm(exc: Exception):
    class Unreachable:
        calls = 0

        def complete(self, system: str, user: str):
            Unreachable.calls += 1
            raise exc

    return Unreachable()


def test_a_rate_limit_is_not_retried() -> None:
    """Retrying a 429 spends quota we have just been told we do not have."""
    import httpx

    from app.llm import ModelUnavailable

    response = httpx.Response(429, request=httpx.Request("POST", "https://x"))
    llm = _raising_llm(httpx.HTTPStatusError("429", request=response.request,
                                             response=response))
    with pytest.raises(ModelUnavailable) as caught:
        understand(llm, "refund ORD-9001", Usage())
    assert "429" in str(caught.value)
    assert type(llm).calls == 1, "a rate limit must not be retried"


def test_a_network_failure_is_reported_as_unavailable() -> None:
    import httpx

    from app.llm import ModelUnavailable

    llm = _raising_llm(httpx.ConnectError("no route to host"))
    with pytest.raises(ModelUnavailable):
        understand(llm, "hello", Usage())


def test_unavailable_is_caught_by_existing_handling() -> None:
    from app.llm import ModelOutputError, ModelUnavailable

    assert issubclass(ModelUnavailable, ModelOutputError)
