"""Gross profit and product margin: what the business kept of each sale after the cost of what it sold.

This is a different measure from the "profit" the rest of the app shows. That one is sales minus every recorded spending, so stock
bought counts as spent the day it arrives; gross profit counts a product's cost only when the product is sold, which is how the
ERPs themselves report profit. Both are right for what they are, and neither replaces the other.

Where the cost comes from: the system a record came from says what the sold goods cost, in the record's extra fields under the
key `cost` (the cost of the goods in that sale, in the business currency's main unit, refunds already allowed for). smePro sends its
cost at sale; the pharmacy sends each line's frozen unit cost, with the cost of units put back on the shelf taken out. A record
with no cost, or one that is not a plain non-negative number, counts as having none recorded: it is never read as "cost nothing".

Nothing is estimated. Gross profit is worked out only on the sales that carry a cost, and it is offered only when those sales are
most of the sales (MIN_COVERAGE); otherwise the answer is "not enough cost on record" with the share that does have it.

  window()    the figures for one stretch of time
  products()  the same by product
  headline()  this period against the one before, for the Analytics page
  margin_squeeze, product_cost_rise, below_cost_sales   findings, in the same shape as app/core/insights.py
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.core.detection import data_start, money_formatter
from app.models.core import BusinessEvent as E

COST_KEY = "cost"
MIN_COVERAGE = 0.80             # share of sales (by value) that must carry a cost before gross profit is offered
WINDOW_DAYS = 30                # a window against the one right before it, as in insights.py
MIN_SALES = 10                  # sales carrying a cost, in each window, before a margin is compared
MARGIN_DROP_POINTS = 3.0        # the margin fell at least this many points
BIG_DROP_POINTS = 6.0
COST_RISE_MIN = 0.05            # a product's cost per unit up at least this much ...
COST_RISE_SHARE_MIN = 0.02      # ... and the product at least this share of the latest window's sales
MIN_PRODUCT_SALES = 3           # a product needs this many sales with a cost, in both windows, to be compared
TOP = 5


def _cost():
    """The cost on a record, or NULL. Only a plain non-negative number counts; text, null or a negative never raises or counts."""
    raw = E.metadata_json[COST_KEY]
    as_number = raw.as_float()
    return case((func.json_typeof(raw) == "number", case((as_number >= 0, as_number), else_=None)), else_=None)


def _base(tenant_id: str, start: datetime, end: datetime):
    return (E.tenant_id == tenant_id, E.entity == "sale", E.validation_status == "validated", E.amount.isnot(None),
            E.timestamp >= start, E.timestamp < end)


def _pct(part: float, whole: float) -> Optional[float]:
    return round(part / whole * 100, 1) if whole else None


def window(db: Session, tenant_id: str, start: datetime, end: datetime) -> dict:
    """{sales, sales_with_cost, revenue, revenue_with_cost, cost, gross_profit, margin_pct, coverage_pct, available}.
    gross_profit and margin_pct are on the sales that carry a cost only, never scaled up to the rest."""
    c = _cost()
    n, n_c, rev, rev_c, cost = db.query(
        func.count(E.id), func.count(c), func.coalesce(func.sum(E.amount), 0),
        func.coalesce(func.sum(case((c.isnot(None), E.amount), else_=0)), 0), func.coalesce(func.sum(c), 0),
    ).filter(*_base(tenant_id, start, end)).one()
    rev, rev_c, cost = float(rev), float(rev_c), float(cost)
    coverage = (rev_c / rev) if rev > 0 else None
    profit = rev_c - cost
    return {"sales": int(n), "sales_with_cost": int(n_c), "revenue": round(rev, 2), "revenue_with_cost": round(rev_c, 2),
            "cost": round(cost, 2), "gross_profit": round(profit, 2), "margin_pct": _pct(profit, rev_c),
            "coverage_pct": None if coverage is None else round(coverage * 100, 1),
            "available": bool(n_c and coverage is not None and coverage >= MIN_COVERAGE)}


def products(db: Session, tenant_id: str, start: datetime, end: datetime) -> dict[str, dict]:
    """{product: {sales, units, revenue, cost, profit, margin_pct, unit_cost}} over the sales that carry a cost.
    The unit cost is the middle value of the per-sale cost per unit, so one odd sale (a part-refunded one) does not move it."""
    c = _cost()
    per_unit = c / func.nullif(E.quantity, 0)
    rows = (db.query(E.product_id, func.count(c), func.coalesce(func.sum(E.quantity), 0), func.sum(E.amount), func.sum(c),
                     func.percentile_cont(0.5).within_group(per_unit))
            .filter(*_base(tenant_id, start, end), c.isnot(None), E.product_id.isnot(None))
            .group_by(E.product_id).all())
    out = {}
    for product, n, units, rev, cost, unit_cost in rows:
        rev, cost = float(rev or 0), float(cost or 0)
        out[product] = {"sales": int(n), "units": float(units or 0), "revenue": round(rev, 2), "cost": round(cost, 2),
                        "profit": round(rev - cost, 2), "margin_pct": _pct(rev - cost, rev),
                        "unit_cost": None if unit_cost is None else float(unit_cost)}
    return out


def headline(db: Session, tenant_id: str, per) -> dict:
    """For the Analytics page: this period's gross profit beside the one before, and the products that earn and lose most."""
    cur = window(db, tenant_id, per.start, per.end)
    prev = window(db, tenant_id, per.prev_start, per.prev_end) if per.prev_start is not None else None
    out = {"available": cur["available"], "coverage_pct": cur["coverage_pct"], "min_coverage_pct": int(MIN_COVERAGE * 100),
           "current": cur, "previous": prev if prev and prev["available"] else None, "best": [], "worst": []}
    if cur["available"]:
        table = sorted(({"name": p, **v} for p, v in products(db, tenant_id, per.start, per.end).items()), key=lambda r: -r["profit"])
        out["best"] = [r for r in table if r["profit"] > 0][:TOP]
        out["worst"] = sorted((r for r in table if r["profit"] < 0), key=lambda r: r["profit"])[:TOP]
    return out


# ---------------- findings ----------------

def _two_windows(db: Session, tenant_id: str, now: datetime):
    """(this window, the one before) when the records span both whole windows, else None: an earlier window that is not fully on
    record cannot be told from a start-up."""
    first = data_start(db, tenant_id)
    w = timedelta(days=WINDOW_DAYS)
    if first is None or first > now - 2 * w:
        return None
    return (now - w, now), (now - 2 * w, now - w)


def margin_squeeze(db: Session, tenant_id: str, now: datetime) -> Optional[dict]:
    win = _two_windows(db, tenant_id, now)
    if not win:
        return None
    (c0, c1), (p0, p1) = win
    cur, prev = window(db, tenant_id, c0, c1), window(db, tenant_id, p0, p1)
    if not (cur["available"] and prev["available"]) or min(cur["sales_with_cost"], prev["sales_with_cost"]) < MIN_SALES:
        return None
    drop = prev["margin_pct"] - cur["margin_pct"]
    if drop < MARGIN_DROP_POINTS:
        return None
    fmt = money_formatter(db, tenant_id)
    now_p, before_p = products(db, tenant_id, c0, c1), products(db, tenant_id, p0, p1)
    moves = sorted(((p, now_p.get(p, {}).get("profit", 0.0) - before_p.get(p, {}).get("profit", 0.0)) for p in set(now_p) | set(before_p)),
                   key=lambda kv: kv[1])
    drivers = [(p, d) for p, d in moves[:3] if d < 0]
    lost = drop / 100 * cur["revenue_with_cost"]
    why = (f"Gross margin over the last {WINDOW_DAYS} days is {cur['margin_pct']:.1f}%, against {prev['margin_pct']:.1f}% in the {WINDOW_DAYS} days before. "
           "The same sales now leave less after what the goods cost. "
           + (("The biggest falls in profit were " + ", ".join(f"{p} ({fmt(d)})" for p, d in drivers) + ".") if drivers else
              "The fall is spread across many products."))
    return {"kind": "margin_squeeze", "title": "You keep less of each sale",
            "severity": "high" if drop >= BIG_DROP_POINTS else "medium",
            "what": f"Gross margin fell {drop:.1f} points, from {prev['margin_pct']:.1f}% to {cur['margin_pct']:.1f}%.", "why": why,
            "since": c0.date().isoformat(),
            "cost": {"amount": round(lost, 2), "basis": f"profit given up on the last {WINDOW_DAYS} days' sales compared with the margin the {WINDOW_DAYS} days before"},
            "evidence": [{"label": "Gross margin now", "value": f"{cur['margin_pct']:.1f}%"}, {"label": f"Gross margin {WINDOW_DAYS} days before", "value": f"{prev['margin_pct']:.1f}%"},
                         {"label": "Gross profit now", "value": fmt(cur["gross_profit"])}, {"label": "Gross profit before", "value": fmt(prev["gross_profit"])},
                         {"label": "Sales counted (with a cost)", "value": f"{cur['sales_with_cost']} and {prev['sales_with_cost']}"}],
            "fix": ["Check whether the cost of the products listed rose, and whether a price was cut or a discount given on them.",
                    "Ask suppliers about the products with the biggest fall, or move the selling price to follow the cost.",
                    "Look at discounts: more or deeper discounts take margin straight out of each sale."],
            "rows": [{"product": p, "profit_change": round(d, 2)} for p, d in drivers]}


def product_cost_rise(db: Session, tenant_id: str, now: datetime) -> Optional[dict]:
    win = _two_windows(db, tenant_id, now)
    if not win:
        return None
    (c0, c1), (p0, p1) = win
    cur, prev = window(db, tenant_id, c0, c1), window(db, tenant_id, p0, p1)
    if not (cur["available"] and prev["available"]) or cur["revenue"] <= 0:
        return None
    now_p, before_p = products(db, tenant_id, c0, c1), products(db, tenant_id, p0, p1)
    up = []
    for p, n in now_p.items():
        b = before_p.get(p)
        if not b or min(n["sales"], b["sales"]) < MIN_PRODUCT_SALES or not n["unit_cost"] or not b["unit_cost"]:
            continue
        rise = n["unit_cost"] / b["unit_cost"] - 1
        if rise >= COST_RISE_MIN and n["revenue"] >= cur["revenue"] * COST_RISE_SHARE_MIN:
            up.append((p, b["unit_cost"], n["unit_cost"], rise, (n["unit_cost"] - b["unit_cost"]) * n["units"]))
    if not up:
        return None
    up.sort(key=lambda t: -t[4])
    fmt = money_formatter(db, tenant_id)
    extra = sum(t[4] for t in up)
    return {"kind": "product_cost_rise", "title": "Products costing you more",
            "severity": "high" if extra >= cur["gross_profit"] * 0.10 > 0 else "medium",
            "what": f"{len(up)} product{'s' if len(up) != 1 else ''} cost at least {COST_RISE_MIN:.0%} more per unit than in the {WINDOW_DAYS} days before.",
            "why": (f"The biggest rise is {up[0][0]}: {fmt(up[0][1])} a unit before, {fmt(up[0][2])} now ({up[0][3]:+.0%}). "
                    f"On what was sold, the higher costs took about {fmt(extra)} of profit unless the selling price rose with them."),
            "since": c0.date().isoformat(),
            "cost": {"amount": round(extra, 2), "basis": f"extra cost on the units sold in the last {WINDOW_DAYS} days, compared with the unit cost the {WINDOW_DAYS} days before"},
            "evidence": [{"label": "Products with a cost rise", "value": str(len(up))}],
            "fix": ["Ask the supplier why the price rose, and get a competing quote for the products at the top of the list.",
                    "If the rise is lasting, raise the selling price; if it is a one-off, note when it should come back down.",
                    "Check the next delivery's cost against this one."],
            "rows": [{"product": p, "cost_before": round(b, 2), "cost_now": round(a, 2), "change_pct": round(r * 100, 1)} for p, b, a, r, _ in up[:TOP]]}


def below_cost_sales(db: Session, tenant_id: str, now: datetime) -> Optional[dict]:
    c0, c1 = now - timedelta(days=WINDOW_DAYS), now
    cur = window(db, tenant_id, c0, c1)
    if not cur["available"]:
        return None
    first = data_start(db, tenant_id)
    if first is None or first > now - timedelta(days=7):
        return None                                           # a few days of records cannot say a product loses money
    losers = [(p, v) for p, v in products(db, tenant_id, c0, c1).items() if v["profit"] < 0 and v["sales"] >= MIN_PRODUCT_SALES]
    if not losers:
        return None
    losers.sort(key=lambda kv: kv[1]["profit"])
    fmt = money_formatter(db, tenant_id)
    loss = -sum(v["profit"] for _, v in losers)
    return {"kind": "below_cost_sales", "title": "Products selling for less than they cost", "severity": "high",
            "what": f"{len(losers)} product{'s' if len(losers) != 1 else ''} sold for less than the goods cost over the last {WINDOW_DAYS} days.",
            "why": (f"{losers[0][0]} brought in {fmt(losers[0][1]['revenue'])} on goods that cost {fmt(losers[0][1]['cost'])}. "
                    "Every sale of these products takes money out of the business."),
            "since": c0.date().isoformat(),
            "cost": {"amount": round(loss, 2), "basis": f"gross loss on these products in the last {WINDOW_DAYS} days"},
            "evidence": [{"label": "Products selling below cost", "value": str(len(losers))}],
            "fix": ["Check the selling price against the cost: a price or a cost may have been entered wrongly.",
                    "Raise the price, renegotiate the cost, or stop selling the product at this price.",
                    "If it is a deliberate loss-leader, check it is bringing in other sales."],
            "rows": [{"product": p, "revenue": v["revenue"], "cost": v["cost"], "loss": round(-v["profit"], 2), "sales": v["sales"]} for p, v in losers[:TOP]]}
