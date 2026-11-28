"""What is under "why did profit change": products, stock timing, refunds, gross profit and supplier prices, from the records.

Every expected figure is worked out by hand in a comment."""
import datetime as dt

import pytest

from app.core.business_questions import answer_question, compute_profit_breakdown
from app.core.db import SessionLocal
from app.models.core import BusinessEvent, Connector
from tests.conftest import _make_tenant

NOW = dt.datetime.utcnow().replace(hour=9, minute=0, second=0, microsecond=0)


@pytest.fixture()
def db():
    s = SessionLocal()
    yield s
    s.close()


class Books:
    def __init__(self, db, name):
        self.db, self.t = db, _make_tenant(name)
        c = Connector(tenant_id=self.t, name="ERP", connector_type="file", expected_frequency="periodic", is_active=True)
        db.add(c); db.commit()
        self.c = c.id
        self.sale(65, 10, product="Anchor")                      # records reach back past both windows, so neither is all-time

    def _add(self, **kw):
        self.db.add(BusinessEvent(tenant_id=self.t, connector_id=self.c, source="t", validation_status="validated", **kw))

    def sale(self, days_ago, amount, cost="absent", product="Sugar"):
        self._add(entity="sale", event_type="sale.recorded", timestamp=NOW - dt.timedelta(days=days_ago), amount=amount, quantity=1,
                  product_id=product, metadata_json={} if cost == "absent" else {"cost": cost})

    def purchase(self, days_ago, amount, supplier="Acme", product="Sugar", qty=10):
        self._add(entity="expense", event_type="expense.purchase", timestamp=NOW - dt.timedelta(days=days_ago), amount=amount, quantity=qty,
                  supplier_id=supplier, product_id=product)

    def spend(self, days_ago, amount):
        self._add(entity="expense", event_type="expense.bookkeeping", timestamp=NOW - dt.timedelta(days=days_ago), amount=amount)

    def refund(self, days_ago, amount):
        self._add(entity="refund", event_type="refund.issued", timestamp=NOW - dt.timedelta(days=days_ago), amount=amount)

    def done(self):
        self.db.commit()
        return self


def stock_buying_books(db, name):
    """Sales and the cost of what was sold are identical in both periods; only the stock bought differs."""
    b = Books(db, name)
    for d in (35, 45): b.sale(d, 500, 200)                # before: sales 1000, cost of goods 400
    for d in (5, 15): b.sale(d, 500, 200)                 # now:    sales 1000, cost of goods 400
    b.purchase(40, 300); b.spend(50, 100)                 # before: stock received 300, other spending 100
    b.purchase(10, 900); b.spend(20, 100)                 # now:    stock received 900, other spending 100
    return b.done()


def test_profit_after_spending_fell_but_the_cause_is_stock_timing_and_the_numbers_say_so(db):
    b = stock_buying_books(db, "pd1")
    r = compute_profit_breakdown(db, b.t, 30, NOW + dt.timedelta(hours=1))
    # profit after spending: now 1000 - (900 + 100) = 0; before 1000 - (300 + 100) = 600; change -600
    assert (r["profit"]["current"], r["profit"]["previous"], r["profit"]["change"]) == (0, 600, -600)
    d = r["drivers"]
    # gross profit is 600 in both periods (1000 sales less 400 cost), so none of the fall is selling less profitably
    assert (d["gross_profit"]["now"], d["gross_profit"]["before"], d["gross_profit"]["change"]) == (600, 600, 0)
    # stock received rose 600 while the cost of what was sold did not move: the whole -600 is stock timing
    assert d["stock_timing"] == {"stock_received_change": 600, "cost_of_goods_change": 0, "profit_effect": -600, "claim": "calculation"}
    assert [(k["name"], k["now"], k["before"], k["change"]) for k in d["spending_by_kind"]] == [("Stock received", 900, 300, 600), ("Other recorded spending", 100, 100, 0)]
    assert d["sales_by_product"] == [] and d["refunds"] is None, "sales did not change in total, so no product is blamed"
    # the same supplier's product went from 30.00 to 90.00 a unit: (90 - 30) x 10 units = 600 extra
    assert d["supplier_prices"][0]["supplier"] == "Acme" and d["supplier_prices"][0]["extra_cost"] == 600 and d["supplier_prices"][0]["change_pct"] == 200.0
    assert all(x["claim"] in ("observation", "calculation") for k in ("spending_by_kind", "supplier_prices") for x in d[k])


def test_the_plain_answer_states_it_and_never_claims_a_cause(db):
    b = stock_buying_books(db, "pd2")
    a = answer_question(db, b.t, "why did my profit fall", 30)
    assert a["answered"] and a["intent"] == "profit"
    text = a["answer"]
    assert "stock timing" in text and "stock received rose by" in text
    assert "Sugar from Acme now costs 200% more per unit" in text
    for banned in ("because of", "caused by", "due to your", "as a result of"):
        assert banned not in text
    assert a["evidence"]["drivers"]["stock_timing"]["profit_effect"] == -600


def test_when_sales_fell_the_products_behind_it_are_named_in_the_direction_of_the_fall(db):
    b = Books(db, "pd3")
    for d in (35, 45): b.sale(d, 500, product="Sugar")
    b.sale(40, 500, product="Rice")
    b.sale(5, 200, product="Sugar"); b.sale(15, 200, product="Sugar"); b.sale(10, 500, product="Rice")
    b.done()
    d = compute_profit_breakdown(db, b.t, 30, NOW + dt.timedelta(hours=1))["drivers"]
    # sales 1500 -> 900. Sugar 1000 -> 400 (-600) fell with the total; Rice 500 -> 500 did not move
    assert d["sales_by_product"] == [{"name": "Sugar", "now": 400, "before": 1000, "change": -600, "claim": "observation"}]
    assert "Products are matched by the name the source system records." in d["limitations"]


def test_refunds_are_reported_when_there_are_any(db):
    b = stock_buying_books(db, "pd4")
    b.refund(40, 50); b.refund(10, 120); b.done()
    d = compute_profit_breakdown(db, b.t, 30, NOW + dt.timedelta(hours=1))["drivers"]
    assert d["refunds"] == {"now": 120, "before": 50, "change": 70, "claim": "observation"}


def test_without_cost_on_record_gross_profit_and_stock_timing_are_left_out_and_it_says_so(db):
    b = Books(db, "pd5")
    for d in (35, 45): b.sale(d, 500)
    for d in (5, 15): b.sale(d, 500)
    b.purchase(40, 300); b.purchase(10, 900); b.done()
    d = compute_profit_breakdown(db, b.t, 30, NOW + dt.timedelta(hours=1))["drivers"]
    assert d["gross_profit"] is None and d["stock_timing"] is None
    assert any("Gross profit is not shown" in x for x in d["limitations"])


def test_partial_cost_coverage_is_stated_and_stock_timing_is_not_worked_out(db):
    b = Books(db, "pd6")
    for d in (35, 45): b.sale(d, 500, 200)
    b.sale(5, 500, 200); b.sale(15, 500, 200); b.sale(12, 100)         # now: 1100 sales, 1000 carry a cost (90.9%): enough for gross profit, not for timing
    b.purchase(40, 300); b.purchase(10, 900); b.done()
    d = compute_profit_breakdown(db, b.t, 30, NOW + dt.timedelta(hours=1))["drivers"]
    assert d["gross_profit"] is not None and d["stock_timing"] is None
    assert any("how much of the change is stock timing is not worked out" in x for x in d["limitations"])


def test_many_sales_with_no_product_are_flagged(db):
    b = Books(db, "pd7")
    for d in (35, 45): b.sale(d, 500)
    b.sale(5, 300); b.sale(15, 700, product=None); b.done()
    d = compute_profit_breakdown(db, b.t, 30, NOW + dt.timedelta(hours=1))["drivers"]
    assert any("70% of this period's sales have no product recorded" in x for x in d["limitations"])
