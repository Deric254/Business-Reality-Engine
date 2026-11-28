"""Expiry exposure (from the stock snapshots) and supplier price rises (from received purchases).

Every expected figure is worked out by hand in a comment."""
import datetime as dt

import pytest

from app.core import insights
from app.core.clock import utcnow
from app.core.db import SessionLocal
from app.core.expiry import expiry_exposure
from app.core.supplier_prices import supplier_price_rise, unit_costs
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

    def stock(self, product, meta, days_ago=0, qty=10, unit=5.0, eid=None):
        self.db.add(BusinessEvent(tenant_id=self.t, connector_id=self.c, source="t", entity="stock", event_type="stock.snapshot", entity_id=eid or f"stock:{product}",
                                  timestamp=NOW - dt.timedelta(days=days_ago), quantity=qty, amount=unit, product_id=product, validation_status="validated",
                                  metadata_json={"label": product, **meta}))

    def purchase(self, days_ago, supplier, product, qty, amount, status="validated", eid=None):
        self.db.add(BusinessEvent(tenant_id=self.t, connector_id=self.c, source="t", entity="expense", event_type="expense.purchase", entity_id=eid,
                                  timestamp=NOW - dt.timedelta(days=days_ago), amount=amount, quantity=qty, supplier_id=supplier, product_id=product,
                                  validation_status=status))

    def sale(self, days_ago, amount):
        self.db.add(BusinessEvent(tenant_id=self.t, connector_id=self.c, source="t", entity="sale", event_type="sale.recorded",
                                  timestamp=NOW - dt.timedelta(days=days_ago), amount=amount, validation_status="validated"))

    def done(self):
        self.db.commit()
        return self


def test_expiry_exposure_totals_what_is_expired_and_what_is_about_to_be(db):
    b = Books(db, "ex1")
    b.stock("Panadol", {"expired_value": 27.0, "expired_units": 3, "expiring_value": 0, "expiring_units": 0})
    b.stock("Amoxil", {"expired_value": 20.0, "expired_units": 4, "expiring_value": 15.5, "expiring_units": 5})
    b.stock("Cough Syrup", {"expired_value": 0, "expired_units": 0, "expiring_value": 12.0, "expiring_units": 6})
    b.stock("Fine", {"expired_value": 0, "expired_units": 0, "expiring_value": 0, "expiring_units": 0})
    b.done()
    f = expiry_exposure(db, b.t, utcnow())
    # expired 27 + 20 = 47; expiring 15.5 + 12 = 27.5; impact 74.5; three products hold it, the one with nothing at risk is not listed
    assert f["severity"] == "high" and f["cost"]["amount"] == 74.5
    assert {e["label"]: e["value"] for e in f["evidence"]}["Already expired"].replace(",", "").split()[-1] in ("47", "47.00")
    assert [r["product"] for r in f["rows"]] == ["Amoxil", "Panadol", "Cough Syrup"]      # by value at risk: 35.5, 27, 12
    assert f["rows"][0] == {"product": "Amoxil", "expired_value": 20.0, "expired_units": 4.0, "expiring_value": 15.5, "expiring_units": 5.0}
    assert "3 products hold it" in f["why"] and "may have changed" not in f["why"]


def test_only_expiring_stock_is_a_watch_not_a_problem(db):
    b = Books(db, "ex2")
    b.stock("Cough Syrup", {"expired_value": 0, "expiring_value": 12.0, "expiring_units": 6})
    b.done()
    assert expiry_exposure(db, b.t, utcnow())["severity"] == "medium"


def test_an_old_snapshot_is_shown_with_its_age_never_as_current(db):
    b = Books(db, "ex3")
    b.stock("Amoxil", {"expired_value": 20.0, "expired_units": 4}, days_ago=9)
    b.done()
    f = expiry_exposure(db, b.t, utcnow())
    age = (utcnow() - (NOW - dt.timedelta(days=9))).days
    assert f"{age} days ago, so it may have changed since" in f["why"] and "1 product holds it" in f["why"] and f["since"] == (NOW - dt.timedelta(days=9)).date().isoformat()


def test_silent_when_the_source_sends_no_expiry_or_nothing_is_at_risk(db):
    none_sent = Books(db, "ex4"); none_sent.stock("Widget", {}); none_sent.done()
    assert expiry_exposure(db, none_sent.t, utcnow()) is None
    clean = Books(db, "ex5"); clean.stock("Widget", {"expired_value": 0, "expiring_value": 0}); clean.done()
    assert expiry_exposure(db, clean.t, utcnow()) is None
    assert expiry_exposure(db, Books(db, "ex6").t, utcnow()) is None


def test_values_that_are_not_plain_non_negative_numbers_are_ignored(db):
    b = Books(db, "ex7")
    for i, bad in enumerate(("n/a", "12", None, True, -5, [1])):
        b.stock(f"Bad{i}", {"expired_value": bad})
    b.stock("Good", {"expired_value": 8.0})
    b.done()
    f = expiry_exposure(db, b.t, utcnow())
    assert f["cost"]["amount"] == 8.0 and [r["product"] for r in f["rows"]] == ["Good"]


def test_only_the_newest_snapshot_of_a_product_counts(db):
    b = Books(db, "ex8")
    b.stock("Amoxil", {"expired_value": 99.0}, days_ago=5, eid="stock:old-table:Amoxil")     # the same product from two tables: the latest wins
    b.stock("Amoxil", {"expired_value": 20.0}, days_ago=0, eid="stock:new-table:Amoxil")
    b.done()
    assert expiry_exposure(db, b.t, utcnow())["cost"]["amount"] == 20.0


def _two_windows(b):
    b.purchase(65, "Acme", "Anchor", 1, 10)                       # purchases reach back past two whole windows
    for d, qty, amount in ((40, 10, 100), (36, 10, 100)):         # the window before: Sugar from Acme 20 units for 200 = 10.00 a unit
        b.purchase(d, "Acme", "Sugar", qty, amount)
    for d, qty, amount in ((8, 10, 120), (4, 10, 120)):           # this window: 20 units for 240 = 12.00 a unit (+20%)
        b.purchase(d, "Acme", "Sugar", qty, amount)
    for d in (38, 6):                                             # a steady product so the total is not all Sugar
        b.purchase(d, "Acme", "Oil", 10, 300)


def test_a_supplier_price_rise_is_found_with_exact_extra_cost(db):
    b = Books(db, "sp1"); _two_windows(b); b.done()
    f = supplier_price_rise(db, b.t, utcnow())
    # (12.00 - 10.00) x 20 units bought now = 40
    assert f["cost"]["amount"] == 40.0 and f["severity"] == "high"          # 40 is 5.4% of the 740 bought in the last 30 days
    assert f["rows"] == [{"supplier": "Acme", "product": "Sugar", "cost_before": 10.0, "cost_now": 12.0, "change_pct": 20.0}]
    assert "Sugar from Acme" in f["why"]


def test_a_different_supplier_is_never_mistaken_for_a_price_rise(db):
    b = Books(db, "sp2")
    b.purchase(65, "Acme", "Anchor", 1, 10)
    for d in (40, 36): b.purchase(d, "Acme", "Sugar", 10, 100)
    for d in (8, 4): b.purchase(d, "Cheaper-Co", "Sugar", 10, 300)  # a new, dearer supplier: the pair (supplier, product) was not bought before
    b.done()
    assert supplier_price_rise(db, b.t, utcnow()) is None


def test_silent_without_two_windows_of_purchases_or_when_prices_hold(db):
    young = Books(db, "sp3")
    for d in (40, 36): young.purchase(d, "Acme", "Sugar", 10, 100)
    for d in (8, 4): young.purchase(d, "Acme", "Sugar", 10, 150)
    young.done()
    assert supplier_price_rise(db, young.t, utcnow()) is None, "only 40 days of purchases: the earlier window is not on record"
    flat = Books(db, "sp4"); flat.purchase(65, "Acme", "Anchor", 1, 10)
    for d in (40, 36, 8, 4): flat.purchase(d, "Acme", "Sugar", 10, 100)
    flat.done()
    assert supplier_price_rise(db, flat.t, utcnow()) is None


def test_unit_cost_is_total_over_total_not_an_average_of_averages_and_skips_unusable_rows(db):
    b = Books(db, "sp5")
    b.purchase(3, "Acme", "Sugar", 10, 100)     # 10.00 a unit
    b.purchase(2, "Acme", "Sugar", 30, 480)     # 16.00 a unit -> (100 + 480) / 40 = 14.50, not (10 + 16) / 2 = 13
    b.purchase(2, "Acme", "Sugar", 0, 50)       # no quantity: cannot give a unit cost
    b.purchase(2, "Acme", "Sugar", 5, 0)        # no amount
    b.purchase(2, "Acme", "Sugar", 5, 99, status="rejected")
    b.purchase(2, None, "Sugar", 5, 99)         # no supplier
    b.done()
    got = unit_costs(db, b.t, NOW - dt.timedelta(days=30), NOW + dt.timedelta(days=1))
    assert got == {("Acme", "Sugar"): {"units": 40.0, "spend": 580.0, "unit_cost": 14.5, "purchases": 2}}


def test_both_findings_flow_through_the_existing_alerts(db):
    b = Books(db, "al1"); _two_windows(b)
    b.sale(70, 100); b.stock("Amoxil", {"expired_value": 20.0, "expired_units": 4}); b.done()
    kinds = {f["kind"] for f in insights.findings(db, b.t, utcnow())}
    assert {"expiry_exposure", "supplier_price_rise"} <= kinds
