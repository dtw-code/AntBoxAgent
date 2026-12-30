"""Settings. Business date is fixed so demos and evals never expire."""
from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

try:  # optional: .env is not present in CI or in a fresh clone
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - dotenv is a convenience only
    pass


def as_of_date() -> date:
    """The fixed business date (CONTRACT.md). Every window is measured against it."""
    return date.fromisoformat(os.getenv("AS_OF_DATE", "2026-12-30"))


# --- Rule-sheet constants (CONTRACT.md "Rule sheet"). ------------------------
# Rule 1: refund window from delivery, by account tier.
TIER_WINDOW_DAYS: dict[str, int] = {"standard": 30, "plus": 45, "enterprise": 60}
# Rule 2: electronics window, every tier.
ELECTRONICS_WINDOW_DAYS = 15
# Rule 7: verified defect window, overrides rule 2.
DEFECT_WINDOW_DAYS = 90

# Rule 3: restocking fee starts after this many days from delivery.
FEE_FREE_DAYS = 14
RESTOCKING_RATE_BASE = Decimal("0.15")
# Rule 4: dated addendum.
ADDENDUM_EFFECTIVE_DATE = date(2026, 12, 1)
RESTOCKING_RATE_ADDENDUM = Decimal("0.10")

# Rule 5: regions with no restocking fee.
FEE_EXEMPT_REGIONS = frozenset({"EU"})
# Rule 3: tiers with no restocking fee.
FEE_EXEMPT_TIERS = frozenset({"enterprise"})

# Rule 9: escalate instead of auto-refunding.
ESCALATION_AMOUNT_LIMIT = Decimal("25000")  # strictly above this escalates
ESCALATION_REFUND_COUNT = 3
ESCALATION_REFUND_WINDOW_DAYS = 90

# Chaos recovery (CONTRACT.md).
MAX_REFUND_ATTEMPTS = 3


# --- Model and cost ----------------------------------------------------------
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
LLM_TIMEOUT_SECONDS = 45.0
LLM_RETRIES = 1  # one retry on invalid JSON, then escalate

# The configured model reasons at length by default: ~1,700 output tokens and
# 46s for a four-line answer. Both of this agent's model tasks are narrow —
# classify an intent, word an answer from sections it was handed — and every
# decision that matters is made in code, so the reasoning buys nothing here.
# Measured: 46s -> under 2s with it off. Capping max_tokens instead truncates
# the reasoning mid-flight and yields invalid JSON, so it is not the lever.
LLM_DISABLE_REASONING = True
LLM_MAX_TOKENS = 800  # a bound on a runaway reply, well clear of a normal one

# The model is free, so real spend is 0. These are list prices for a comparable
# paid model, used only to show an estimate. Labelled as an estimate in the UI.
ESTIMATED_USD_PER_1M_INPUT = Decimal("0.06")
ESTIMATED_USD_PER_1M_OUTPUT = Decimal("0.06")

RETRIEVAL_K = 6
