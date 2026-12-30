"""The eval world, built straight from `supabase/seed.sql`.

Parsing the seed rather than restating it means an eval can never quietly
disagree with the data the live system uses.
"""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from app import config
from app.models import Account, Order, OrderSnapshot, PolicyChunk, Shipment

SEED = Path(__file__).resolve().parent.parent / "supabase" / "seed.sql"
POLICY_DIR = Path(__file__).resolve().parent.parent / "data" / "policies"

ACCOUNTS = {
    "A-IN": Account("A-IN", "Mira Sen", "mira@example.test", "standard", "IN"),
    "A-PLUS": Account("A-PLUS", "Kabir Rao", "kabir@example.test", "plus", "IN"),
    "A-ENT": Account("A-ENT", "Cedar Supply", "cedar@example.test", "enterprise", "US"),
    "A-EU": Account("A-EU", "Lena Beck", "lena@example.test", "standard", "EU"),
    "A-HIST": Account("A-HIST", "Dev Roy", "dev@example.test", "standard", "IN"),
    "A-US": Account("A-US", "River Hale", "river@example.test", "standard", "US"),
}

# Seeded past refunds, from the last insert in seed.sql.
PRE_REFUNDED = {"ORD-9221", "ORD-9222", "ORD-9223"}


def _fields(row: str) -> list[str]:
    return [value.strip().strip("'") for value in re.findall(r"'[^']*'|[^,]+", row)]


def load_orders() -> dict[str, OrderSnapshot]:
    text = SEED.read_text(encoding="utf-8")
    block = text.split("insert into fixtures values", 1)[1].split(";", 1)[0]
    as_of = config.as_of_date()

    snapshots: dict[str, OrderSnapshot] = {}
    by_account: dict[str, int] = {}
    for raw in re.findall(r"\(([^()]*)\)", block):
        number, account, item, category, price, days, final_sale, verified, status, notes = _fields(raw)
        order_id = f"ORD-{number}"
        day_count = None if days == "null" else int(days)
        delivered_at = as_of - timedelta(days=day_count) if day_count is not None else None
        if order_id in PRE_REFUNDED:
            by_account[account] = by_account.get(account, 0) + 1

        snapshots[order_id] = OrderSnapshot(
            order=Order(
                id=order_id, account_id=account, item=item, category=category,  # type: ignore[arg-type]
                amount=Decimal(price), shipping_fee=Decimal("65"),
                final_sale=final_sale == "true", defect_verified=verified == "true",
                ordered_at=as_of - timedelta(days=(day_count or 0) + 3),
                customer_notes=notes,
            ),
            account=ACCOUNTS[account],
            shipment=Shipment(order_id, status, delivered_at),  # type: ignore[arg-type]
            already_refunded=order_id in PRE_REFUNDED,
            recent_refund_count=0,
        )

    # Rule 9 counts refunds per account, not per order.
    return {
        order_id: OrderSnapshot(
            order=snap.order, account=snap.account, shipment=snap.shipment,
            already_refunded=snap.already_refunded,
            recent_refund_count=by_account.get(snap.order.account_id, 0),
        )
        for order_id, snap in snapshots.items()
    }


def load_policy_chunks() -> list[PolicyChunk]:
    """One `##` section of each document, exactly as Codex loads them."""
    chunks: list[PolicyChunk] = []
    for path in sorted(POLICY_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        title = text.splitlines()[0].lstrip("# ").strip()
        for match in re.finditer(r"^## (.+?)\n(.*?)(?=\n## |\Z)", text, re.S | re.M):
            chunks.append(
                PolicyChunk(
                    doc_id=path.stem, doc_title=title,
                    section=match.group(1).strip(), body=match.group(2).strip(),
                    score=0.0,
                )
            )
    return chunks
