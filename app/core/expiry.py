"""Stock that has expired or is about to: money sitting on the shelf in goods that can no longer be sold, or soon cannot.

The source system says, per product, what its batches that are past their expiry date and its batches that expire within
EXPIRING_DAYS cost, in the stock record's extra fields: expired_value / expired_units and expiring_value / expiring_units (the
cost of those batches, in the business currency's main unit). Both ERPs send them with each stock snapshot.

Only what the records say is reported: how much of the soon-to-expire stock will still sell in time is not estimated here
(the pharmacy app's own report makes that estimate, from its own selling pace). A snapshot is a position at a time, so the
finding says when it is as of and says so when that is more than STALE_DAYS old. No figure from the source is read unless it
is a plain non-negative number.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.core.detection import money_formatter
from app.models.core import BusinessEvent as E

EXPIRING_DAYS = 30        # what the source counts as "expiring": batches that expire within this many days (agent/profiles)
STALE_DAYS = 3            # a snapshot older than this is shown with its age, never as if it were current
TOP = 5


def _num(meta: Optional[dict], key: str) -> Optional[float]:
    v = (meta or {}).get(key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None


def _latest_stock(db: Session, tenant_id: str):
    """The newest stock record per product, with its extra fields."""
    return (db.query(E.product_id, E.metadata_json, E.timestamp)
            .filter(E.tenant_id == tenant_id, E.entity == "stock", E.validation_status == "validated", E.product_id.isnot(None))
            .order_by(E.product_id, E.timestamp.desc()).distinct(E.product_id).all())


def expiry_exposure(db: Session, tenant_id: str, now: datetime) -> Optional[dict]:
    rows, reported = [], False
    for product, meta, ts in _latest_stock(db, tenant_id):
        vals = {k: _num(meta, k) for k in ("expired_value", "expired_units", "expiring_value", "expiring_units")}
        if any(v is not None for v in vals.values()):
            reported = True
        ev, xv = vals["expired_value"] or 0.0, vals["expiring_value"] or 0.0
        if ev > 0 or xv > 0:
            rows.append(((meta or {}).get("label") or product, ev, vals["expired_units"] or 0.0, xv, vals["expiring_units"] or 0.0, ts))
    if not reported or not rows:
        return None                                   # the source does not send expiry, or nothing is at risk
    fmt = money_formatter(db, tenant_id)
    expired, expiring = sum(r[1] for r in rows), sum(r[3] for r in rows)
    as_of = max(r[5] for r in rows)
    age = (now - as_of).days
    rows.sort(key=lambda r: -(r[1] + r[3]))
    parts = ([f"{fmt(expired)} is already past its expiry date"] if expired > 0 else []) + \
            ([f"{fmt(expiring)} expires within {EXPIRING_DAYS} days"] if expiring > 0 else [])
    return {"kind": "expiry_exposure", "title": "Stock past or close to its expiry date",
            "severity": "high" if expired > 0 else "medium",
            "what": " and ".join(parts).capitalize() + ", at cost.",
            "why": (f"{len(rows)} product{'s' if len(rows) != 1 else ''} {'holds' if len(rows) == 1 else 'hold'} it. Expired goods cannot be sold and are a write-off; "
                    f"goods about to expire are a write-off unless they sell first. This is the stock position as of {as_of.date().isoformat()}"
                    + (f", {age} days ago, so it may have changed since" if age > STALE_DAYS else "") + "."),
            "since": as_of.date().isoformat(),
            "cost": {"amount": round(expired + expiring, 2), "basis": f"stock at cost that is past its expiry date or expires within {EXPIRING_DAYS} days; some of the latter may still sell"},
            "evidence": [{"label": "Already expired", "value": fmt(expired)}, {"label": f"Expiring within {EXPIRING_DAYS} days", "value": fmt(expiring)},
                         {"label": "Stock position as of", "value": as_of.date().isoformat()}],
            "fix": ["Take expired stock off the shelf and record it as a write-off or a supplier return, as your supplier allows.",
                    "Move, discount or promote the goods expiring soonest first.",
                    "Reorder less of the products that keep expiring."],
            "rows": [{"product": n, "expired_value": round(ev, 2), "expired_units": eu, "expiring_value": round(xv, 2), "expiring_units": xu}
                     for n, ev, eu, xv, xu, _ in rows[:TOP]]}
