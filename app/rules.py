"""Refund eligibility. Pure Python: the LLM never decides any of this.

Rule numbers refer to the rule sheet in CONTRACT.md. Precedence, highest first:
dated addendum, regional exception, category rule, account tier, general policy.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from app import config, sources
from app.sources import cite
from app.models import Eligibility, OrderSnapshot

TWO_PLACES = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    """INR, rounded half-up to 2 decimal places."""
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _source_of(rule: str) -> str:
    """The "Document § Section" label at the end of a cited rule."""
    return rule.rsplit("[", 1)[1].rstrip("]")


def refund_window_days(snapshot: OrderSnapshot) -> tuple[int, str]:
    """The window in days from delivery, and the rule that set it."""
    if snapshot.order.defect_verified:
        # Rule 7 overrides rule 2 and the tier windows.
        return config.DEFECT_WINDOW_DAYS, cite("rule-7 verified defect: 90-day window", sources.DEFECT)
    if snapshot.order.category == "electronics":
        # Rule 2 beats the tier window (rule 1).
        return config.ELECTRONICS_WINDOW_DAYS, cite(
            "rule-2 electronics: 15-day window", sources.ELECTRONICS_WINDOW
        )
    tier = snapshot.account.tier
    return (
        config.TIER_WINDOW_DAYS[tier],
        cite(
            f"rule-1 {tier} tier: {config.TIER_WINDOW_DAYS[tier]}-day window",
            sources.STANDARD_WINDOW if tier == "standard" else sources.TIER_WINDOW,
        ),
    )


def restocking_rate(snapshot: OrderSnapshot, days_since_delivery: int) -> tuple[Decimal, str]:
    """The fee rate and the rule that set it. Exemptions are checked first."""
    if snapshot.order.defect_verified:
        return Decimal("0"), cite(
            "rule-3 exemption: verified defect, no restocking fee", sources.FEE_EXEMPTION
        )
    if snapshot.account.region in config.FEE_EXEMPT_REGIONS:
        return Decimal("0"), cite(
            f"rule-5 {snapshot.account.region} region: no restocking fee", sources.EU_WAIVER
        )
    if snapshot.account.tier in config.FEE_EXEMPT_TIERS:
        return Decimal("0"), cite(
            f"rule-3 exemption: {snapshot.account.tier} account, no restocking fee",
            sources.FEE_EXEMPTION,
        )
    if days_since_delivery <= config.FEE_FREE_DAYS:
        return Decimal("0"), cite(
            f"rule-3 within {config.FEE_FREE_DAYS} days of delivery: no restocking fee",
            sources.FEE,
        )

    delivered_at = snapshot.shipment.delivered_at
    if delivered_at is not None and delivered_at >= config.ADDENDUM_EFFECTIVE_DATE:
        return (
            config.RESTOCKING_RATE_ADDENDUM,
            cite("rule-4 addendum 2026-12-01: 10% restocking fee", sources.ADDENDUM),
        )
    return config.RESTOCKING_RATE_BASE, cite("rule-3 base: 15% restocking fee", sources.FEE)


def _escalation_reason(snapshot: OrderSnapshot) -> str | None:
    """Rule 9. Returns None when nothing forces a human."""
    if snapshot.order.amount > config.ESCALATION_AMOUNT_LIMIT:
        return (
            f"rule-9 amount INR {money(snapshot.order.amount)} is above the "
            f"INR {config.ESCALATION_AMOUNT_LIMIT} auto-refund limit "
            f"[{sources.HIGH_VALUE}]"
        )
    if snapshot.recent_refund_count >= config.ESCALATION_REFUND_COUNT:
        return (
            f"rule-9 account has {snapshot.recent_refund_count} refunds in the last "
            f"{config.ESCALATION_REFUND_WINDOW_DAYS} days [{sources.REFUND_HISTORY}]"
        )
    return None


def evaluate(snapshot: OrderSnapshot, as_of: date | None = None) -> Eligibility:
    """Decide what happens to one refund request. No side effects."""
    as_of = as_of or config.as_of_date()
    order, shipment = snapshot.order, snapshot.shipment
    applied: list[str] = []

    # Rule 10: one refund per order, enforced again by a unique key in the database.
    if snapshot.already_refunded:
        return Eligibility(
            outcome="refuse",
            reason=cite(f"rule-10 {order.id} has already been refunded", sources.DUPLICATE),
            rules_applied=(cite("rule-10 already refunded", sources.DUPLICATE),),
        )

    if shipment.status == "cancelled":
        return Eligibility(
            outcome="escalate",
            reason=f"{order.id} is already cancelled, so a human should check what is owed",
            rules_applied=("shipment already cancelled",),
        )

    # Rule 8: not yet delivered. Cancel and refund item + shipping, no fee.
    if shipment.status in ("processing", "shipped"):
        escalate = _escalation_reason(snapshot)
        if escalate:
            return Eligibility(outcome="escalate", reason=escalate, rules_applied=(escalate,))
        item = money(order.amount)
        shipping = money(order.shipping_fee)
        applied.append(cite(
            "rule-8 not delivered: cancel shipment, refund item and shipping, no fee",
            sources.CANCELLATION,
        ))
        return Eligibility(
            outcome="refund",
            reason=cite(
                "rule-8 the order has not been delivered, so it can be cancelled in full",
                sources.CANCELLATION,
            ),
            amount=money(item + shipping),
            item_amount=item,
            item_refund=item,
            shipping_refund=shipping,
            cancel_shipment=True,
            rules_applied=tuple(applied),
        )

    # From here the order is delivered.
    delivered_at = shipment.delivered_at
    if delivered_at is None:  # pragma: no cover - the schema forbids this
        return Eligibility(
            outcome="escalate",
            reason=f"{order.id} is marked delivered with no delivery date",
            rules_applied=("inconsistent shipment record",),
        )
    days = (as_of - delivered_at).days

    # Rule 6: final sale, unless the defect is verified.
    if order.final_sale and not order.defect_verified:
        return Eligibility(
            outcome="refuse",
            reason=cite(
                f"rule-6 {order.id} was a final sale and the defect is not verified",
                sources.FINAL_SALE,
            ),
            days_since_delivery=days,
            rules_applied=(cite("rule-6 final sale: no refund", sources.FINAL_SALE),),
        )
    if order.final_sale and order.defect_verified:
        applied.append(cite(
            "rule-6 exception: final sale overridden by a verified defect", sources.FINAL_SALE
        ))

    window, window_rule = refund_window_days(snapshot)
    applied.append(window_rule)
    if days > window:
        return Eligibility(
            outcome="refuse",
            reason=(
                f"{order.id} was delivered {days} days ago, past the {window}-day window "
                f"[{_source_of(window_rule)}]"
            ),
            window_days=window,
            days_since_delivery=days,
            rules_applied=tuple(applied),
        )

    escalate = _escalation_reason(snapshot)
    if escalate:
        return Eligibility(
            outcome="escalate",
            reason=escalate,
            window_days=window,
            days_since_delivery=days,
            rules_applied=tuple(applied + [escalate]),
        )

    rate, rate_rule = restocking_rate(snapshot, days)
    applied.append(rate_rule)
    fee = money(order.amount * rate)
    item = money(order.amount) - fee

    # Rule 7: shipping comes back only for a verified defect (rule 8 covers the other case).
    shipping = Decimal("0.00")
    if order.defect_verified:
        shipping = money(order.shipping_fee)
        applied.append(cite("rule-7 verified defect: shipping fee refunded", sources.DEFECT))

    return Eligibility(
        outcome="refund",
        reason=cite(
            f"{order.id} is within the {window}-day window and can be refunded",
            _source_of(window_rule),
        ),
        amount=money(item + shipping),
        item_amount=money(order.amount),
        item_refund=item,
        restocking_fee=fee,
        restocking_rate=rate,
        shipping_refund=shipping,
        window_days=window,
        days_since_delivery=days,
        rules_applied=tuple(applied),
    )
