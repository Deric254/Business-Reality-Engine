"""Gross profit and product margin: the cost the source system sends with each sale, worked out only where it is on record.

Every expected figure is worked out by hand in a comment, so a test fails when the arithmetic is wrong, not only when it crashes."""
import datetime as dt

import pytest

from app.core import gross_profit as gp
from app.core import insights
from app.core.analytics import build_analytics
from app.core.clock import utcnow
from app.core.db import SessionLocal
from app.models.alerts import Alert
from app.models.core import BusinessEvent, Connector
from tests.conftest import _make_tenant

NOW = dt.datetime.utcnow().replace(hour=9, minute=0, second=0, microsecond=0)


@pytest.fixture()
def db():
    s = SessionLocal()
    yield s
    s.close()


class Shop:
    def __init__(self, db, name):
        self.db = db
        self.t = _make_tenant(name)
        c = Connector(tenant_id=self.t, name="Books", connector_type="file", expected_frequency="periodic", is_active=True)
        db.add(c)
        db.commit()
        self.c = c.id

    def sale(self, days_ago, amount, cost="absent", product="Sugar", qty=1, status="validated"):
        meta = {} if cost == "absent" else {"cost": cost}
        self.db.add(BusinessEvent(tenant_id=self.t, connector_id=self.c, source="t", entity="sale", event_type="sale.recorded",
                                  timestamp=NOW - dt.timedelta(days=days_ago), amount=amount, quantity=qty, product_id=product,
                                  validation_status=status, metadata_json=meta))

    def done(self):
        self.db.commit()
        return self


def span(days_ago_start, days_ago_end):
    return NOW - dt.timedelta(days=days_ago_start), NOW - dt.timedelta(days=days_ago_end)


def test_gross_profit_is_worked_out_only_on_sales_that_carry_a_cost(db):
    s = Shop(db, "gp1")
    s.sale(2, 100, 40); s.sale(3, 200, 150); s.sale(4, 300, 100)
    s.sale(5, 500)                                                  # no cost recorded: it must not be read as "cost nothing"
    s.done()
    w = gp.window(db, s.t, *span(30, -1))
    # revenue 1100; with a cost 100 + 200 + 300 = 600; cost 40 + 150 + 100 = 290; profit 310; margin 310 / 600 = 51.7%; coverage 600 / 1100 = 54.5%
    assert (w["revenue"], w["revenue_with_cost"], w["cost"], w["gross_profit"]) == (1100, 600, 290, 310)
    assert w["margin_pct"] == 51.7 and w["coverage_pct"] == 54.5 and w["sales"] == 4 and w["sales_with_cost"] == 3
    assert w["available"] is False, "under 80% of sales carry a cost: no gross profit is offered"

    s2 = Shop(db, "gp2")
    s2.sale(2, 100, 40); s2.sale(3, 200, 150); s2.sale(4, 300, 100); s2.sale(5, 50)      # 600 of 650 = 92.3% carry a cost
    s2.done()
    w2 = gp.window(db, s2.t, *span(30, -1))
    assert w2["available"] is True and w2["coverage_pct"] == 92.3 and w2["gross_profit"] == 310, "profit is not scaled up to the sale without a cost"


def test_a_cost_that_is_not_a_plain_number_is_ignored_and_never_breaks_the_query(db):
    s = Shop(db, "gp3")
    s.sale(2, 100, 40)
    for bad in ("n/a", "12", None, True, -5, [1], {"a": 1}):
        s.sale(3, 100, bad)
    s.done()
    w = gp.window(db, s.t, *span(30, -1))
    assert w["sales"] == 8 and w["sales_with_cost"] == 1 and w["cost"] == 40, "only the real number counts"
    assert gp.products(db, s.t, *span(30, -1))["Sugar"]["sales"] == 1


def test_records_that_failed_validation_are_not_counted(db):
    s = Shop(db, "gp4")
    s.sale(2, 100, 40); s.sale(3, 900, 1, status="rejected")
    s.done()
    assert gp.window(db, s.t, *span(30, -1))["revenue"] == 100


def test_products_report_revenue_cost_profit_margin_and_the_middle_unit_cost(db):
    s = Shop(db, "gp5")
    for cost in (10, 10, 10, 10, 100):                              # one odd sale (say a part-refunded one) must not move the unit cost
        s.sale(2, 50, cost, "Sugar", qty=1)
    s.sale(3, 200, 120, "Rice", qty=4)                              # 30 a unit
    s.done()
    p = gp.products(db, s.t, *span(30, -1))
    assert p["Sugar"] == {"sales": 5, "units": 5.0, "revenue": 250, "cost": 140, "profit": 110, "margin_pct": 44.0, "unit_cost": 10.0}
    assert p["Rice"]["unit_cost"] == 30.0 and p["Rice"]["profit"] == 80 and p["Rice"]["margin_pct"] == 40.0


def _history(s):
    s.sale(65, 100, 40, "Anchor")                                   # records reach back past two whole windows


def test_margin_squeeze_is_found_with_exact_cost_and_the_products_behind_it(db):
    s = Shop(db, "gp6"); _history(s)
    for d in range(33, 45):                                         # the window before: 12 sales of 100 costing 40 = 60% margin
        s.sale(d, 100, 40, "Sugar")
    for d in range(1, 13):                                          # this window: 12 sales of 100 costing 80 = 20% margin
        s.sale(d, 100, 80, "Sugar")
    s.done()
    f = {x["kind"]: x for x in insights.findings(db, s.t, utcnow())}["margin_squeeze"]
    assert f["severity"] == "high"                                  # fell 40 points
    # profit given up: 40 points of the 1200 this window sold = 480
    assert f["cost"]["amount"] == 480.0
    assert f["rows"] and f["rows"][0]["product"] == "Sugar" and f["rows"][0]["profit_change"] == -480
    assert any(e["value"] == "20.0%" for e in f["evidence"]) and any(e["value"] == "60.0%" for e in f["evidence"])


def test_no_squeeze_when_margin_holds_or_the_earlier_window_is_not_on_record(db):
    steady = Shop(db, "gp7"); _history(steady)
    for d in list(range(33, 45)) + list(range(1, 13)):
        steady.sale(d, 100, 40, "Sugar")
    steady.done()
    assert "margin_squeeze" not in {x["kind"] for x in insights.findings(db, steady.t, utcnow())}

    young = Shop(db, "gp8")                                         # the same fall, but only 40 days of records: a start-up, not a squeeze
    for d in range(33, 40):
        young.sale(d, 100, 40)
    for d in range(1, 13):
        young.sale(d, 100, 80)
    young.done()
    assert "margin_squeeze" not in {x["kind"] for x in insights.findings(db, young.t, utcnow())}


def test_product_cost_rise_is_found_per_product(db):
    s = Shop(db, "gp9"); _history(s)
    for d in (34, 36, 38, 40):                                      # Sugar cost 10 a unit the window before ...
        s.sale(d, 50, 10, "Sugar", qty=1)
    for d in (2, 4, 6, 8):                                          # ... 12 now: +20%
        s.sale(d, 50, 12, "Sugar", qty=1)
    for d in range(1, 9):                                           # a steady product that makes the Sugar rise worth looking at
        s.sale(d, 100, 40, "Oil", qty=1)
    for d in range(33, 41):
        s.sale(d, 100, 40, "Oil", qty=1)
    s.done()
    f = {x["kind"]: x for x in insights.findings(db, s.t, utcnow())}["product_cost_rise"]
    # (12 - 10) a unit on the 4 units sold now = 8
    assert f["cost"]["amount"] == 8.0
    assert [r["product"] for r in f["rows"]] == ["Sugar"]
    assert f["rows"][0]["cost_before"] == 10.0 and f["rows"][0]["cost_now"] == 12.0 and f["rows"][0]["change_pct"] == 20.0


def test_below_cost_sales_name_the_product_and_the_loss(db):
    s = Shop(db, "gp10"); _history(s)
    for d in (2, 4, 6, 8):                                          # 4 sales of 10 costing 15: loses 5 each
        s.sale(d, 10, 15, "Loss Leader")
    for d in range(1, 12):
        s.sale(d, 100, 40, "Oil")
    s.sale(3, 10, 15, "Two Only"); s.sale(5, 10, 15, "Two Only")    # only two sales: not enough to say it loses money
    s.done()
    f = {x["kind"]: x for x in insights.findings(db, s.t, utcnow())}["below_cost_sales"]
    assert f["cost"]["amount"] == 20.0 and [r["product"] for r in f["rows"]] == ["Loss Leader"]
    assert f["rows"][0]["revenue"] == 40 and f["rows"][0]["cost"] == 60 and f["rows"][0]["loss"] == 20


def test_nothing_is_found_without_cost_data(db):
    s = Shop(db, "gp11"); s.sale(65, 100); [s.sale(d, 100) for d in range(1, 40)]
    s.done()
    kinds = {x["kind"] for x in insights.findings(db, s.t, utcnow())}
    assert not kinds & {"margin_squeeze", "product_cost_rise", "below_cost_sales"}


def test_the_findings_become_alerts_and_clear_when_the_problem_goes(db):
    s = Shop(db, "gp12"); _history(s)
    for d in range(33, 45):
        s.sale(d, 100, 40)
    for d in range(1, 13):
        s.sale(d, 100, 80)
    s.done()
    insights.detect_insights(db, s.t, utcnow())
    a = db.query(Alert).filter(Alert.tenant_id == s.t, Alert.evidence["dedup_key"].as_string() == "insight:margin_squeeze").one()
    assert a.state.value == "detected" and a.title == "You keep less of each sale"


def test_analytics_carries_gross_profit_beside_profit_after_spending(db):
    s = Shop(db, "gp13")
    s.sale(2, 1000, 400, "Sugar"); s.sale(3, 3000, 3300, "Rice"); s.sale(40, 500, 200, "Sugar")      # Rice loses 300
    db.add(BusinessEvent(tenant_id=s.t, connector_id=s.c, source="t", entity="expense", event_type="expense.x",
                         timestamp=NOW - dt.timedelta(days=5), amount=700, validation_status="validated"))
    s.done()
    a = build_analytics(db, s.t, 30)
    g = a["headline"]["gross_profit"]
    # this period: revenue 4000, cost 3700 -> gross profit 300, margin 7.5%; the 30 days before: 500 - 200 = 300
    assert g["available"] is True and g["current"]["gross_profit"] == 300 and g["current"]["margin_pct"] == 7.5
    assert g["previous"]["gross_profit"] == 300 and g["coverage_pct"] == 100.0
    assert [r["name"] for r in g["best"]] == ["Sugar"] and g["best"][0]["profit"] == 600
    assert [r["name"] for r in g["worst"]] == ["Rice"] and g["worst"][0]["profit"] == -300
    # the existing figure is unchanged and keeps its own meaning: sales minus recorded spending
    assert a["headline"]["profit"]["current"] == 4000 - 700


def test_analytics_says_so_when_there_is_not_enough_cost_on_record(db):
    s = Shop(db, "gp14")
    s.sale(2, 1000, 400); s.sale(3, 3000); s.done()                 # only 25% of sales carry a cost
    g = build_analytics(db, s.t, 30)["headline"]["gross_profit"]
    assert g["available"] is False and g["coverage_pct"] == 25.0 and g["best"] == [] and g["worst"] == []
    assert g["min_coverage_pct"] == 80
