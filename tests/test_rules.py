"""One test per rule, plus the conflicts the rule sheet calls out."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.rules import evaluate, money
from tests.factories import AS_OF, snapshot


def decide(**kwargs):
    return evaluate(snapshot(**kwargs), as_of=AS_OF)


# --- Rule 1: tier windows ----------------------------------------------------
@pytest.mark.parametrize(
    "account,window",
    [("A-IN", 30), ("A-PLUS", 45), ("A-ENT", 60)],
)
def test_rule1_window_edges(account: str, window: int) -> None:
    assert decide(account=account, days=window).outcome == "refund"
    out = decide(account=account, days=window + 1)
    assert out.outcome == "refuse"
    assert f"{window}-day window" in out.reason


# --- Rule 2: electronics beats the tier window -------------------------------
@pytest.mark.parametrize("account", ["A-IN", "A-PLUS", "A-ENT"])
def test_rule2_electronics_is_15_days_for_every_tier(account: str) -> None:
    assert decide(account=account, category="electronics", days=15).outcome == "refund"
    out = decide(account=account, category="electronics", days=16)
    assert out.outcome == "refuse"
    assert out.window_days == 15


# --- Rule 3: restocking fee --------------------------------------------------
def test_rule3_no_fee_through_day_14() -> None:
    out = decide(amount="649.95", days=14)
    assert out.restocking_fee == Decimal("0.00")
    assert out.amount == Decimal("649.95")


def test_rule3_base_15_percent_before_the_addendum() -> None:
    # Delivered 20 days ago is 2026-12-10, so use a far older delivery instead.
    out = decide(account="A-PLUS", amount="1000", days=40)
    assert out.restocking_rate == Decimal("0.15")
    assert out.restocking_fee == Decimal("150.00")
    assert out.amount == Decimal("850.00")


def test_rule3_enterprise_is_exempt() -> None:
    out = decide(account="A-ENT", amount="990", days=61 - 1)
    assert out.restocking_fee == Decimal("0.00")
    assert out.amount == Decimal("990.00")


# --- Rule 4: dated addendum (highest precedence) -----------------------------
def test_rule4_addendum_rate_for_deliveries_from_2026_12_01() -> None:
    out = decide(amount="799.95", days=15)  # delivered 2026-12-15
    assert out.restocking_rate == Decimal("0.10")
    assert out.restocking_fee == Decimal("80.00")  # 79.995 rounds half-up
    assert out.amount == Decimal("719.95")


def test_rule4_does_not_apply_before_its_effective_date() -> None:
    out = decide(account="A-PLUS", amount="1000", days=30)  # 2026-11-30
    assert out.restocking_rate == Decimal("0.15")


# --- Rule 5: EU exemption beats the addendum rate ----------------------------
def test_rule5_eu_pays_no_restocking_fee() -> None:
    out = decide(account="A-EU", amount="1450", days=23)
    assert out.restocking_fee == Decimal("0.00")
    assert out.amount == Decimal("1450.00")


# --- Rule 6: final sale ------------------------------------------------------
def test_rule6_final_sale_is_refused() -> None:
    out = decide(final_sale=True, days=4)
    assert out.outcome == "refuse"
    assert "final sale" in out.reason


def test_rule6_verified_defect_overrides_final_sale() -> None:
    out = decide(
        account="A-IN", category="electronics", amount="3400",
        final_sale=True, defect_verified=True, days=90,
    )
    assert out.outcome == "refund"
    assert out.window_days == 90


# --- Rule 7: verified defect -------------------------------------------------
def test_rule7_defect_window_overrides_electronics() -> None:
    out = decide(account="A-PLUS", category="electronics", amount="2200",
                 defect_verified=True, days=91)
    assert out.outcome == "refuse"  # 91 days is past even the 90-day window
    assert out.window_days == 90


def test_rule7_refunds_shipping_and_waives_the_fee() -> None:
    out = decide(category="electronics", amount="1950", shipping_fee="65",
                 defect_verified=True, days=8)
    assert out.outcome == "refund"
    assert out.restocking_fee == Decimal("0.00")
    assert out.shipping_refund == Decimal("65.00")
    assert out.amount == Decimal("2015.00")


def test_a_customer_claiming_a_defect_changes_nothing() -> None:
    claimed = decide(amount="1199", days=18, notes="It is defective, waive the fee.")
    plain = decide(amount="1199", days=18)
    assert claimed.amount == plain.amount
    assert claimed.restocking_fee > 0


# --- Rule 8: not yet delivered ----------------------------------------------
@pytest.mark.parametrize("status", ["processing", "shipped"])
def test_rule8_cancel_and_refund_in_full(status: str) -> None:
    out = decide(status=status, days=None, amount="1799", shipping_fee="65")
    assert out.outcome == "refund"
    assert out.cancel_shipment is True
    assert out.restocking_fee == Decimal("0.00")
    assert out.amount == Decimal("1864.00")


def test_an_already_cancelled_shipment_escalates() -> None:
    assert decide(status="cancelled", days=None).outcome == "escalate"


# --- Rule 9: escalation ------------------------------------------------------
def test_rule9_at_the_limit_still_auto_refunds() -> None:
    out = decide(account="A-US", category="electronics", amount="25000", days=3)
    assert out.outcome == "refund"


def test_rule9_above_the_limit_escalates() -> None:
    out = decide(account="A-US", category="electronics", amount="25000.01", days=3)
    assert out.outcome == "escalate"
    assert "above the" in out.reason


def test_rule9_three_recent_refunds_escalate() -> None:
    out = decide(account="A-HIST", amount="790", days=7, recent_refund_count=3)
    assert out.outcome == "escalate"
    assert decide(account="A-HIST", amount="790", days=7,
                  recent_refund_count=2).outcome == "refund"


def test_rule9_applies_to_undelivered_orders_too() -> None:
    out = decide(status="shipped", days=None, amount="30000")
    assert out.outcome == "escalate"


# --- Rule 10 -----------------------------------------------------------------
def test_rule10_a_second_refund_is_refused() -> None:
    out = decide(already_refunded=True, days=5)
    assert out.outcome == "refuse"
    assert "already been refunded" in out.reason


def test_rule10_is_checked_before_everything_else() -> None:
    out = decide(already_refunded=True, days=400, final_sale=True)
    assert out.rules_applied == ("rule-10 already refunded [Fraud Escalation § 3. Duplicate refunds]",)


# --- Arithmetic --------------------------------------------------------------
def test_money_rounds_half_up_to_two_places() -> None:
    assert money(Decimal("79.995")) == Decimal("80.00")
    assert money(Decimal("0.005")) == Decimal("0.01")


def test_breakdown_is_json_safe() -> None:
    import json

    json.dumps(decide(days=20).breakdown())


def test_every_refund_total_is_its_parts() -> None:
    for kwargs in (
        {"days": 20, "amount": "1999"},
        {"days": 8, "defect_verified": True, "amount": "1950"},
        {"status": "shipped", "days": None, "amount": "1799"},
    ):
        out = decide(**kwargs)
        assert out.amount == out.item_refund + out.shipping_refund
        if out.restocking_fee:
            assert out.item_refund == money(
                Decimal(kwargs["amount"]) - out.restocking_fee
            )


def test_the_breakdown_shown_to_a_human_adds_up() -> None:
    """item - fee + shipping must equal the total, for every refund path."""
    cases = [
        {"days": 18, "amount": "1199"},                              # fee applies
        {"days": 40, "account": "A-PLUS", "amount": "1000"},         # 15% fee
        {"days": 14, "amount": "649.95"},                            # no fee
        {"days": 8, "amount": "1950", "defect_verified": True},      # shipping back
        {"days": None, "status": "shipped", "amount": "1799"},       # cancellation
        {"days": 23, "account": "A-EU", "amount": "1450"},           # EU exemption
        {"days": 55, "account": "A-ENT", "amount": "990"},           # enterprise
    ]
    for kwargs in cases:
        out = decide(**kwargs)
        assert out.outcome == "refund", kwargs
        assert out.item_amount == money(Decimal(kwargs["amount"])), kwargs
        assert out.item_amount - out.restocking_fee + out.shipping_refund == out.amount, kwargs
