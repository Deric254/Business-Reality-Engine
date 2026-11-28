"""What moved profit: the evidence behind "why did profit change", worked out from the records and never estimated.

The profit answer has always said whether sales or spending moved profit. This adds what is under those two lines, each as a typed
claim so nothing reads as more than it is: an **observation** is a recorded amount that changed; a **calculation** is arithmetic on
recorded amounts; neither says why a customer or supplier acted as they did, and none says the change was caused by anything.

  sales_by_product    which products' sales rose or fell, in the direction sales moved overall
  spending_by_kind    stock received against the other recorded spending
  refunds             refunds paid out, this period against the one before
  gross_profit        what the goods sold cost (app/core/gross_profit.py), when most sales carry a cost
  stock_timing        how much of the change in profit comes from buying more or less stock than was sold, which profit after
                      spending counts when stock arrives and gross profit counts when it is sold
  supplier_prices     the same supplier's product costing more per unit (app/core/supplier_prices.py)

Every part is left out when its records are not there, and `limitations` says what the figures do not cover.
"""
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import gross_profit as gp
from app.core.supplier_prices import price_rises, unit_costs
from app.models.core import BusinessEvent as E

TOP = 3
UNATTRIBUTED_NOTE_FROM = 0.20      # say so when this share of sales has no product recorded
STOCK_KIND = "expense.purchase"    # what the ERP profiles call stock received


def _valid(tenant_id: str, entity: str, start: datetime, end: datetime):
    return (E.tenant_id == tenant_id, E.entity == entity, E.validation_status == "validated", E.amount.isnot(None),
            E.timestamp >= start, E.timestamp < end)


def _sums(db: Session, tenant_id: str, entity: str, column, start: datetime, end: datetime) -> dict:
    rows = db.query(column, func.coalesce(func.sum(E.amount), 0)).filter(*_valid(tenant_id, entity, start, end)).group_by(column).all()
    return {k: float(v) for k, v in rows}


def _moves(now: dict, before: dict, up: bool) -> list[dict]:
    """The biggest changes that went the same way as the total, as {name, now, before, change}."""
    rows = [{"name": k, "now": round(now.get(k, 0.0), 2), "before": round(before.get(k, 0.0), 2), "change": round(now.get(k, 0.0) - before.get(k, 0.0), 2)}
            for k in set(now) | set(before) if k is not None]
    rows = [r for r in rows if (r["change"] > 0) == up and r["change"] != 0]
    return sorted(rows, key=lambda r: (-abs(r["change"]), r["name"]))[:TOP]


def compute(db: Session, tenant_id: str, start: datetime, end: datetime, prev_start: datetime, prev_end: datetime) -> dict:
    limits: list[str] = []
    out: dict = {"sales_by_product": [], "spending_by_kind": [], "refunds": None, "gross_profit": None, "stock_timing": None,
                 "supplier_prices": [], "limitations": limits}

    # sales by product, in the direction sales moved overall
    s_now, s_prev = _sums(db, tenant_id, "sale", E.product_id, start, end), _sums(db, tenant_id, "sale", E.product_id, prev_start, prev_end)
    total_now, total_prev = sum(s_now.values()), sum(s_prev.values())
    if total_now != total_prev:
        out["sales_by_product"] = [{**m, "claim": "observation"} for m in _moves(s_now, s_prev, total_now > total_prev)]
    unattributed = s_now.get(None, 0.0)
    if total_now > 0 and unattributed / total_now >= UNATTRIBUTED_NOTE_FROM:
        limits.append(f"{unattributed / total_now:.0%} of this period's sales have no product recorded, so product figures cover the rest.")
    if out["sales_by_product"]:
        limits.append("Products are matched by the name the source system records.")

    # spending: stock received against everything else recorded
    e_now, e_prev = _sums(db, tenant_id, "expense", E.event_type, start, end), _sums(db, tenant_id, "expense", E.event_type, prev_start, prev_end)
    kinds = {}
    for label, pick in (("Stock received", lambda k: k == STOCK_KIND), ("Other recorded spending", lambda k: k != STOCK_KIND)):
        n, b = sum(v for k, v in e_now.items() if pick(k)), sum(v for k, v in e_prev.items() if pick(k))
        kinds[label] = (n, b)
        if n or b:
            out["spending_by_kind"].append({"name": label, "now": round(n, 2), "before": round(b, 2), "change": round(n - b, 2), "claim": "observation"})

    # refunds
    r_now, r_prev = sum(_sums(db, tenant_id, "refund", E.entity, start, end).values()), sum(_sums(db, tenant_id, "refund", E.entity, prev_start, prev_end).values())
    if r_now or r_prev:
        out["refunds"] = {"now": round(r_now, 2), "before": round(r_prev, 2), "change": round(r_now - r_prev, 2), "claim": "observation"}

    # gross profit, and how much of the profit change is stock timing
    g_now, g_prev = gp.window(db, tenant_id, start, end), gp.window(db, tenant_id, prev_start, prev_end)
    if g_now["available"] and g_prev["available"]:
        out["gross_profit"] = {"now": g_now["gross_profit"], "before": g_prev["gross_profit"], "change": round(g_now["gross_profit"] - g_prev["gross_profit"], 2),
                               "margin_now_pct": g_now["margin_pct"], "margin_before_pct": g_prev["margin_pct"], "claim": "calculation"}
        full = min(g_now["coverage_pct"], g_prev["coverage_pct"]) >= 99.5
        stock_now, stock_prev = kinds["Stock received"]
        if full and (stock_now or stock_prev):
            d_stock, d_cogs = stock_now - stock_prev, g_now["cost"] - g_prev["cost"]
            out["stock_timing"] = {"stock_received_change": round(d_stock, 2), "cost_of_goods_change": round(d_cogs, 2),
                                   "profit_effect": round(-(d_stock - d_cogs), 2), "claim": "calculation"}
        elif stock_now or stock_prev:
            limits.append(f"Cost is on record for only {min(g_now['coverage_pct'], g_prev['coverage_pct']):.0f}% of sales in one of the periods, so how much of the change is stock timing is not worked out.")
    else:
        limits.append("Gross profit is not shown: cost is not on record for enough sales in one of the periods.")

    # the same supplier's product costing more
    up, _ = price_rises(unit_costs(db, tenant_id, start, end), unit_costs(db, tenant_id, prev_start, prev_end))
    out["supplier_prices"] = [{"supplier": s, "product": p, "cost_before": round(b, 2), "cost_now": round(a, 2), "change_pct": round(r * 100, 1),
                               "extra_cost": round(x, 2), "claim": "calculation"} for (s, p), b, a, r, x in up[:TOP]]
    return out


def sentences(drivers: dict, money, profit_change: float) -> list[str]:
    """Plain sentences for the deterministic answer, most telling first, never more than three."""
    out: list[str] = []
    st = drivers.get("stock_timing")
    if st and profit_change and abs(st["profit_effect"]) >= abs(profit_change) * 0.25:
        out.append(f"About {money(abs(st['profit_effect']))} of that {'drop' if st['profit_effect'] < 0 else 'rise'} comes from stock timing: stock received "
                   f"{'rose' if st['stock_received_change'] >= 0 else 'fell'} by {money(abs(st['stock_received_change']))} while the cost of what was sold "
                   f"{'rose' if st['cost_of_goods_change'] >= 0 else 'fell'} by {money(abs(st['cost_of_goods_change']))}.")
    sp = drivers.get("sales_by_product")
    if sp:
        out.append(f"The biggest change in sales was {sp[0]['name']}, {'up' if sp[0]['change'] > 0 else 'down'} {money(abs(sp[0]['change']))}.")
    pr = drivers.get("supplier_prices")
    if pr:
        out.append(f"{pr[0]['product']} from {pr[0]['supplier']} now costs {pr[0]['change_pct']:.0f}% more per unit.")
    return out[:3]
