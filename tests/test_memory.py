"""Section 35-40: historical experience in alert detail, similar-case matching, automatic outcome measurement."""
import datetime as dt

from app.core.business_memory import create_case_from_alert, find_similar_cases, measure_case_outcome, measure_due_cases
from app.core.db import SessionLocal
from app.models.alerts import Alert, AlertSeverity, AlertState
from app.models.config import MonitoredMetric
from app.models.core import BusinessEvent, Connector
from tests.conftest import _make_tenant, bearer, register

KEY = "historical_deviation:sale:amount:7d"


def mk_alert(db, t, key=KEY, created=None, title="Sale deterioration detected", state=AlertState.detected, metric="sale.amount", **extra):
    a = Alert(tenant_id=t, severity=AlertSeverity.high, state=state, title=title, what_happened="down",
              created_at=created or dt.datetime.utcnow(),
              evidence={"metric": metric, "period_days": 7, **extra, **({"dedup_key": key} if key else {})})
    db.add(a); db.commit(); db.refresh(a)
    return a


def measured_case(db, t, alert, outcome="Sale amount improved by 20%"):
    c = create_case_from_alert(db, t, alert.id, "doing_this", intervention="Ran a promo")
    c.actual_outcome = outcome; c.attribution_confidence = "medium"; c.outcome_measured_at = dt.datetime.utcnow()
    db.commit()
    return c


def test_similar_matches_same_key_only_and_excludes_self_and_other_tenants():
    db = SessionLocal()
    try:
        t, other = _make_tenant("mem"), _make_tenant("mem2")
        old = mk_alert(db, t, created=dt.datetime.utcnow() - dt.timedelta(days=30))
        measured_case(db, t, old)
        diff = mk_alert(db, t, key="historical_deviation:expense:amount:7d", created=dt.datetime.utcnow() - dt.timedelta(days=20))
        measured_case(db, t, diff)
        foreign = mk_alert(db, other, created=dt.datetime.utcnow() - dt.timedelta(days=10))
        measured_case(db, other, foreign)
        cur = mk_alert(db, t)
        measured_case(db, t, cur, outcome="its own")
        got = find_similar_cases(db, t, cur)
        assert [c.alert_id for c in got] == [old.id]
    finally:
        db.close()


def test_title_fallback_when_no_dedup_key():
    db = SessionLocal()
    try:
        t = _make_tenant("memt")
        old = mk_alert(db, t, key=None, title="Legacy alert"); measured_case(db, t, old)
        cur = mk_alert(db, t, key=None, title="Legacy alert")
        other = mk_alert(db, t, key=None, title="Different"); measured_case(db, t, other)
        assert [c.alert_id for c in find_similar_cases(db, t, cur)] == [old.id]
    finally:
        db.close()


def test_unmeasured_cases_are_not_experience():
    db = SessionLocal()
    try:
        t = _make_tenant("memu")
        old = mk_alert(db, t)
        create_case_from_alert(db, t, old.id, "doing_this")
        assert find_similar_cases(db, t, mk_alert(db, t)) == []
    finally:
        db.close()


def test_alert_detail_returns_historical_experience(client, tenant_a, tenant_b):
    _, _, tokens = register(client, tenant_a); h = bearer(tokens)
    db = SessionLocal()
    try:
        old = mk_alert(db, tenant_a, created=dt.datetime.utcnow() - dt.timedelta(days=30)); measured_case(db, tenant_a, old)
        cur = mk_alert(db, tenant_a); cid = cur.id
    finally:
        db.close()
    d = client.get(f"/api/alerts/{cid}/detail", params={"tenant_id": tenant_a}, headers=h).json()
    assert len(d["historical_experience"]) == 1
    e = d["historical_experience"][0]
    assert e["decision"] == "doing_this" and e["intervention"] == "Ran a promo" and "improved" in e["outcome"]
    assert e["attribution_confidence"] == "medium"
    # the legacy endpoint agrees
    s = client.get(f"/api/cases/similar/{cid}", params={"tenant_id": tenant_a}, headers=h).json()
    assert len(s) == 1
    # another tenant's token cannot read it
    _, _, t2 = register(client, tenant_b)
    assert client.get(f"/api/alerts/{cid}/detail", params={"tenant_id": tenant_a}, headers=bearer(t2)).status_code == 403


def test_measure_due_cases_only_after_window_and_only_once():
    db = SessionLocal()
    try:
        t = _make_tenant("memm")
        conn = Connector(tenant_id=t, name="POS", connector_type="webhook", is_active=True); db.add(conn); db.commit()
        t0 = dt.datetime(2026, 3, 1, 12, 0)
        for day, amt in ((-3, 100), (3, 150)):
            db.add(BusinessEvent(tenant_id=t, connector_id=conn.id, source="t", entity="sale", event_type="sale.x",
                                 timestamp=t0 + dt.timedelta(days=day), amount=amt, validation_status="validated"))
        a = mk_alert(db, t, created=t0)
        case = create_case_from_alert(db, t, a.id, "doing_this")
        db.commit()
        assert measure_due_cases(db, t, t0 + dt.timedelta(days=3)) == 0          # window not elapsed
        assert measure_due_cases(db, t, t0 + dt.timedelta(days=8)) == 1
        db.refresh(case)
        assert "improved by 50.0%" in case.actual_outcome and case.attribution_confidence == "medium"
        assert "does not confirm" in case.actual_outcome                          # never claims causation
        assert measure_due_cases(db, t, t0 + dt.timedelta(days=9)) == 0          # not re-measured
    finally:
        db.close()


def test_case_without_metric_is_skipped_not_fatal():
    db = SessionLocal()
    try:
        t = _make_tenant("memn")
        a = Alert(tenant_id=t, severity=AlertSeverity.high, state=AlertState.detected, title="x", what_happened="y",
                  created_at=dt.datetime(2026, 3, 1), evidence={})
        db.add(a); db.commit()
        create_case_from_alert(db, t, a.id, "doing_this")
        assert measure_due_cases(db, t, dt.datetime(2026, 4, 1)) == 0
    finally:
        db.close()


T0 = dt.datetime(2026, 3, 1, 12, 0)


def _books(db, name):
    t = _make_tenant(name)
    conn = Connector(tenant_id=t, name="POS", connector_type="webhook", is_active=True)
    db.add(conn); db.commit()
    return t, conn.id


def _ev(db, t, conn, entity, day, amount, location=None):
    db.add(BusinessEvent(tenant_id=t, connector_id=conn, source="t", entity=entity, event_type=f"{entity}.x", location=location,
                         timestamp=T0 + dt.timedelta(days=day), amount=amount, validation_status="validated"))


def _outcome(db, t, metric, before, after, **extra):
    """Open a case on `metric` at T0, give it one event 3 days before and one 3 days after, measure it, return the case."""
    entity = metric.split(".")[0]
    conn = db.query(Connector).filter(Connector.tenant_id == t).first().id
    _ev(db, t, conn, entity, -3, before); _ev(db, t, conn, entity, 3, after)
    a = mk_alert(db, t, created=T0, metric=metric)
    case = create_case_from_alert(db, t, a.id, "doing_this")
    db.commit()
    assert measure_due_cases(db, t, T0 + dt.timedelta(days=8)) == 1
    db.refresh(case)
    return case


def test_a_rise_in_spending_is_not_called_an_improvement():
    db = SessionLocal()
    try:
        t, _ = _books(db, "dir1")
        worse = _outcome(db, t, "expense.amount", 100, 120)
        assert "got worse by 20.0%" in worse.actual_outcome and "improved" not in worse.actual_outcome
        assert worse.attribution_confidence == "low", "spending rose 20%: nothing here suggests the intervention helped"
        t2, _ = _books(db, "dir2")
        better = _outcome(db, t2, "expense.amount", 100, 80)
        assert "improved by 20.0%" in better.actual_outcome and "declined" not in better.actual_outcome
        assert better.attribution_confidence == "medium"
    finally:
        db.close()


def test_a_fall_in_sales_is_still_described_as_before():
    db = SessionLocal()
    try:
        t, _ = _books(db, "dir3")
        c = _outcome(db, t, "sale.amount", 100, 70)
        assert "declined further by 30.0%" in c.actual_outcome and c.attribution_confidence == "low"
    finally:
        db.close()


def test_the_owners_own_direction_setting_decides_which_way_is_bad():
    db = SessionLocal()
    try:
        t, _ = _books(db, "dir4")
        db.add(MonitoredMetric(tenant_id=t, entity="refund", field="amount", direction="rise")); db.commit()
        c = _outcome(db, t, "refund.amount", 100, 150)                       # refunds are a cost: the owner said a rise is bad
        assert "got worse by 50.0%" in c.actual_outcome
        t2, _ = _books(db, "dir5")                                            # no setting: the default rule (only spending is cost-like)
        assert "improved by 50.0%" in _outcome(db, t2, "refund.amount", 100, 150).actual_outcome
    finally:
        db.close()


def _margin_case(db, name, **extra):
    t, conn = _books(db, name)
    return t, conn


def test_a_margin_case_is_measured_as_a_margin_not_as_missing_data():
    db = SessionLocal()
    try:
        t, conn = _books(db, "mar1")
        _ev(db, t, conn, "sale", -3, 1000); _ev(db, t, conn, "expense", -3, 600)       # before: 40% kept
        _ev(db, t, conn, "sale", 3, 1000); _ev(db, t, conn, "expense", 3, 700)         # after: 30% kept
        a = mk_alert(db, t, created=T0, metric="profit.margin", branch=None)
        case = create_case_from_alert(db, t, a.id, "doing_this"); db.commit()
        assert measure_due_cases(db, t, T0 + dt.timedelta(days=8)) == 1
        db.refresh(case)
        assert "declined further by 10.0 points (40.0% -> 30.0%)" in case.actual_outcome
        assert "baseline was zero" not in case.actual_outcome and "does not confirm" in case.actual_outcome
        assert case.attribution_confidence == "low"
    finally:
        db.close()


def test_a_branch_margin_case_counts_only_that_branch():
    db = SessionLocal()
    try:
        t, conn = _books(db, "mar2")
        for place, sold, spent_b, spent_a in (("Meru", 1000, 800, 600), ("Nyeri", 5000, 1000, 4000)):
            _ev(db, t, conn, "sale", -3, sold, place); _ev(db, t, conn, "expense", -3, spent_b, place)
            _ev(db, t, conn, "sale", 3, sold, place); _ev(db, t, conn, "expense", 3, spent_a, place)
        a = mk_alert(db, t, created=T0, metric="profit.margin", branch="Meru")
        case = create_case_from_alert(db, t, a.id, "doing_this"); db.commit()
        assert measure_due_cases(db, t, T0 + dt.timedelta(days=8)) == 1
        db.refresh(case)
        assert "the Meru branch's sales improved by 20.0 points (20.0% -> 40.0%)" in case.actual_outcome      # Nyeri's 80% -> 20% is not mixed in
        assert case.attribution_confidence == "medium"
    finally:
        db.close()


def test_a_margin_case_with_no_sales_afterwards_says_so_and_claims_nothing():
    db = SessionLocal()
    try:
        t, conn = _books(db, "mar3")
        _ev(db, t, conn, "sale", -3, 1000); _ev(db, t, conn, "expense", -3, 600)
        a = mk_alert(db, t, created=T0, metric="profit.margin", branch=None)
        case = create_case_from_alert(db, t, a.id, "doing_this"); db.commit()
        assert measure_due_cases(db, t, T0 + dt.timedelta(days=8)) == 1
        db.refresh(case)
        assert "could not be compared" in case.actual_outcome and case.attribution_confidence == "uncertain"
    finally:
        db.close()


def _finding_case(db, name, then, now_amount, state=AlertState.detected, with_cost=True):
    """A case opened from a finding alert whose estimate was `then` when the owner decided and is `now_amount` now."""
    t, _ = _books(db, name)
    cost = {"amount": then, "basis": "stock at cost with no sale in 60 days"} if with_cost else None
    a = mk_alert(db, t, key="insight:dead_stock", created=T0, metric=None, **({"cost": cost} if cost else {}))
    case = create_case_from_alert(db, t, a.id, "doing_this")
    a.evidence = {**a.evidence, **({"cost": {**cost, "amount": now_amount}} if cost and now_amount is not None else {})}
    if cost and now_amount is None:
        a.evidence = {k: v for k, v in a.evidence.items() if k != "cost"}
    a.state = state
    a.resolved_at = T0 + dt.timedelta(days=5) if state == AlertState.resolved else None
    db.commit()
    return t, case


def _measure(db, t, case):
    assert measure_due_cases(db, t, T0 + dt.timedelta(days=8)) == 1, "the scheduled cycle must measure a finding case"
    db.refresh(case)
    return case


def test_a_finding_that_still_shows_but_costs_less_is_reported_as_fallen_never_as_money_saved():
    db = SessionLocal()
    try:
        t, case = _finding_case(db, "fc1", 1000, 600)
        c = _measure(db, t, case)
        assert "still shows" in c.actual_outcome and "fell 40.0%" in c.actual_outcome and "stock at cost with no sale in 60 days" in c.actual_outcome
        assert "not money confirmed saved" in c.actual_outcome and "does not confirm the action caused" in c.actual_outcome
        assert c.attribution_confidence == "medium" and c.outcome_measured_at is not None
    finally:
        db.close()


def test_a_finding_that_costs_more_now_is_reported_as_worse_with_low_confidence():
    db = SessionLocal()
    try:
        t, case = _finding_case(db, "fc2", 1000, 1300)
        c = _measure(db, t, case)
        assert "rose 30.0%" in c.actual_outcome and c.attribution_confidence == "low"
    finally:
        db.close()


def test_a_finding_that_barely_moved_is_reported_as_about_the_same():
    db = SessionLocal()
    try:
        t, case = _finding_case(db, "fc3", 1000, 1050)
        c = _measure(db, t, case)
        assert "stayed about the same" in c.actual_outcome and c.attribution_confidence == "uncertain"
    finally:
        db.close()


def test_a_finding_that_cleared_says_when_and_what_was_at_stake_when_the_owner_decided():
    db = SessionLocal()
    try:
        t, case = _finding_case(db, "fc4", 1000, 1000, state=AlertState.resolved)
        c = _measure(db, t, case)
        assert "no longer shows" in c.actual_outcome and "cleared on 2026-03-06" in c.actual_outcome and "was at stake" in c.actual_outcome
        assert c.attribution_confidence == "medium" and "does not confirm the action caused" in c.actual_outcome
    finally:
        db.close()


def test_a_dismissed_finding_or_one_with_no_estimate_claims_nothing():
    db = SessionLocal()
    try:
        t, case = _finding_case(db, "fc5", 1000, 1000, state=AlertState.dismissed)
        c = _measure(db, t, case)
        assert "dismissed" in c.actual_outcome and c.attribution_confidence == "uncertain"
        t2, case2 = _finding_case(db, "fc6", None, None, with_cost=False)
        c2 = _measure(db, t2, case2)
        assert "no money estimate" in c2.actual_outcome and c2.attribution_confidence == "uncertain"
        t3, case3 = _finding_case(db, "fc7", 1000, None)       # the finding still shows but no longer carries an estimate
        assert "no longer carries a money estimate" in _measure(db, t3, case3).actual_outcome
    finally:
        db.close()


def test_a_finding_case_is_pending_until_its_window_has_passed_and_the_scheduled_cycle_leaves_it_alone():
    db = SessionLocal()
    try:
        t, case = _finding_case(db, "fc8", 1000, 600)
        assert measure_due_cases(db, t, T0 + dt.timedelta(days=2)) == 0
        assert measure_case_outcome(db, t, case.id, T0 + dt.timedelta(days=2))["status"] == "pending"
        db.refresh(case)
        assert case.actual_outcome is None
        assert measure_case_outcome(db, t, case.id, T0 + dt.timedelta(days=8))["status"] == "measured"
    finally:
        db.close()
