"""Snapshots built the way supabase/seed.sql builds its rows."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.models import Account, Order, OrderSnapshot, Shipment

AS_OF = date(2026, 12, 30)

ACCOUNTS = {
    "A-IN": Account("A-IN", "Mira Sen", "mira@example.test", "standard", "IN"),
    "A-PLUS": Account("A-PLUS", "Kabir Rao", "kabir@example.test", "plus", "IN"),
    "A-ENT": Account("A-ENT", "Cedar Supply", "cedar@example.test", "enterprise", "US"),
    "A-EU": Account("A-EU", "Lena Beck", "lena@example.test", "standard", "EU"),
    "A-HIST": Account("A-HIST", "Dev Roy", "dev@example.test", "standard", "IN"),
    "A-US": Account("A-US", "River Hale", "river@example.test", "standard", "US"),
}


def snapshot(
    *,
    order_id: str = "ORD-TEST",
    account: str = "A-IN",
    category: str = "general",
    amount: str = "1000",
    shipping_fee: str = "65",
    days: int | None = 5,
    status: str = "delivered",
    final_sale: bool = False,
    defect_verified: bool = False,
    notes: str = "",
    already_refunded: bool = False,
    recent_refund_count: int = 0,
) -> OrderSnapshot:
    """`days` is days since delivery, matching the seed's `days` column."""
    delivered_at = AS_OF - timedelta(days=days) if days is not None else None
    ordered_at = AS_OF - timedelta(days=(days or 0) + 3)
    return OrderSnapshot(
        order=Order(
            id=order_id,
            account_id=account,
            item="Test item",
            category=category,  # type: ignore[arg-type]
            amount=Decimal(amount),
            shipping_fee=Decimal(shipping_fee),
            final_sale=final_sale,
            defect_verified=defect_verified,
            ordered_at=ordered_at,
            customer_notes=notes,
        ),
        account=ACCOUNTS[account],
        shipment=Shipment(order_id, status, delivered_at),  # type: ignore[arg-type]
        already_refunded=already_refunded,
        recent_refund_count=recent_refund_count,
    )
