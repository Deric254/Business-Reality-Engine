"""What suppliers charge: the cost per unit of the same product from the same supplier, this period against the one before.

Worked out from the purchases that were received: each carries a supplier, a product, a quantity and an amount, so the cost per
unit of a supplier's product is the amount over the quantity, over every purchase of it in the window (never an average of
averages). Only a supplier-and-product pair that was bought in BOTH windows is compared, so a different supplier is never mistaken
for a price rise. A purchase that covers several products cannot be split by product and is left out: the smePro profile sends
one record per purchase line, the pharmacy sends one per order and names a product only when the order has exactly one.
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.detection import money_formatter
from app.models.core import BusinessEvent as E

WINDOW_DAYS = 30
RISE_MIN = 0.05             # cost per unit up at least this much
SHARE_MIN = 0.02            # ... on a pair that is at least this share of the latest window's purchases
TOP = 5


def _base(tenant_id: str, start: datetime, end: datetime):
    return (E.tenant_id == tenant_id, E.entity == "expense", E.event_type == "expense.purchase", E.validation_status == "validated",
            E.supplier_id.isnot(None), E.product_id.isnot(None), E.quantity > 0, E.amount > 0, E.timestamp >= start, E.timestamp < end)


def unit_costs(db: Session, tenant_id: str, start: datetime, end: datetime) -> dict[tuple[str, str], dict]:
    """{(supplier, product): {units, spend, unit_cost, purchases}}."""
    rows = (db.query(E.supplier_id, E.product_id, func.sum(E.quantity), func.sum(E.amount), func.count(E.id))
            .filter(*_base(tenant_id, start, end)).group_by(E.supplier_id, E.product_id).all())
    return {(s, p): {"units": float(u), "spend": float(a), "unit_cost": float(a) / float(u), "purchases": int(n)} for s, p, u, a, n in rows}


def price_rises(cur: dict, prev: dict) -> tuple[list, float]:
    """The supplier products whose cost per unit rose at least RISE_MIN between two windows, biggest extra cost first, with the total
    bought in the later window. One rule, used by the finding and by the profit answer. A pair must be bought in both windows."""
    total = sum(v["spend"] for v in cur.values())
    up = []
    if total > 0:
        for key, n in cur.items():
            b = prev.get(key)
            if b and n["unit_cost"] / b["unit_cost"] - 1 >= RISE_MIN and n["spend"] >= total * SHARE_MIN:
                up.append((key, b["unit_cost"], n["unit_cost"], n["unit_cost"] / b["unit_cost"] - 1, (n["unit_cost"] - b["unit_cost"]) * n["units"]))
    up.sort(key=lambda t: -t[4])
    return up, total


def supplier_price_rise(db: Session, tenant_id: str, now: datetime) -> Optional[dict]:
    w = timedelta(days=WINDOW_DAYS)
    first = (db.query(func.min(E.timestamp)).filter(E.tenant_id == tenant_id, E.entity == "expense", E.event_type == "expense.purchase",
                                                    E.validation_status == "validated").scalar())
    if first is None or first > now - 2 * w:
        return None                                     # purchases must reach back over both whole windows
    cur, prev = unit_costs(db, tenant_id, now - w, now), unit_costs(db, tenant_id, now - 2 * w, now - w)
    up, total = price_rises(cur, prev)
    if not up:
        return None
    fmt = money_formatter(db, tenant_id)
    extra = sum(t[4] for t in up)
    (sup, prod), before, after, rise, _ = up[0]
    return {"kind": "supplier_price_rise", "title": "Suppliers charging more per unit",
            "severity": "high" if extra >= total * 0.05 else "medium",
            "what": f"{len(up)} supplier product{'s' if len(up) != 1 else ''} cost at least {RISE_MIN:.0%} more per unit than in the {WINDOW_DAYS} days before.",
            "why": (f"The biggest is {prod} from {sup}: {fmt(before)} a unit before, {fmt(after)} now ({rise:+.0%}). On what was bought in the last "
                    f"{WINDOW_DAYS} days the higher prices cost about {fmt(extra)} more, which comes out of margin unless selling prices follow."),
            "since": (now - w).date().isoformat(),
            "cost": {"amount": round(extra, 2), "basis": f"extra paid on the units bought in the last {WINDOW_DAYS} days, compared with the same supplier's price the {WINDOW_DAYS} days before"},
            "evidence": [{"label": "Supplier products with a rise", "value": str(len(up))}, {"label": f"Purchases in the last {WINDOW_DAYS} days", "value": fmt(total)}],
            "fix": ["Ask the supplier to explain the rise, and get a competing quote for the largest items.",
                    "If the rise is lasting, move the selling price; if it is a one-off, note when it should come back down.",
                    "Check the next delivery's price against this one."],
            "rows": [{"supplier": s, "product": p, "cost_before": round(b, 2), "cost_now": round(a, 2), "change_pct": round(r * 100, 1)} for (s, p), b, a, r, _ in up[:TOP]]}
