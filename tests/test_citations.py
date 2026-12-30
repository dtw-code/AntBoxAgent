"""Every label the code cites must be a real section of the documents."""
from __future__ import annotations

import pytest

from app import config, sources
from app.rules import evaluate
from evals.world import load_orders, load_policy_chunks

SECTIONS = {chunk.citation for chunk in load_policy_chunks()}


def test_every_source_label_is_a_real_section() -> None:
    assert set(sources.ALL) <= SECTIONS


@pytest.mark.parametrize("order_id", sorted(load_orders()))
def test_every_rule_applied_to_a_seeded_order_is_cited(order_id) -> None:
    verdict = evaluate(load_orders()[order_id], as_of=config.as_of_date())
    for line in (verdict.reason, *verdict.rules_applied):
        assert any(f"[{label}]" in line for label in SECTIONS), line
