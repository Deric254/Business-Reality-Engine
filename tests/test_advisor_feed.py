"""The advisor feed: only licensed-from-a-lead businesses that switched it on, only serious open alerts, only the headline, only with the key."""
import uuid


from app.core.db import SessionLocal
from app.api.advisor_feed import key_hash, register_key
from app.models.alerts import Alert, AlertSeverity, AlertState
from app.models.licence import AdvisorKey
from tests.conftest import bearer
from tests.test_block_c import make_owner
from tests import test_licensing
from tests.test_licensing import activate, issue

master = test_licensing.master            # the same fixture: a signed-in platform owner

PAIR = uuid.uuid4().hex + uuid.uuid4().hex          # new each run, so the shared test database never already knows it
KEY = {"X-Advisor-Key": PAIR}


def licensed_business(client, h, ref):
    k = issue(client, h, label="Test shop", **({"ref": ref} if ref else {}))
    r = activate(client, k["key"])
    assert r.status_code == 200, r.text
    me = client.get("/api/tenants/me", headers=bearer(r.json())).json()
    return me["id"], bearer(r.json()), k["id"]


def raise_alert(tenant_id, title, severity=AlertSeverity.high, state=AlertState.detected):
    with SessionLocal() as db:
        a = Alert(tenant_id=tenant_id, severity=severity, state=state, title=title, what_happened="private detail 123456", evidence={})
        db.add(a); db.commit()


def feed(client, **params):
    with SessionLocal() as db:
        register_key(db, PAIR)                      # a paired CRM (the pairing itself is tested above)
    r = client.get("/api/advisor/alerts", params=params, headers=KEY)
    assert r.status_code == 200, r.text
    return r.json()["alerts"]


def test_the_feed_does_not_exist_until_the_owner_pairs_a_crm_and_only_the_owner_can(client, master):
    other = uuid.uuid4().hex + uuid.uuid4().hex
    assert client.get("/api/advisor/alerts").status_code == 404
    assert client.get("/api/advisor/alerts", headers=KEY).status_code == 404                           # nobody paired yet with this key
    _, ordinary = make_owner(client, "ordinary")
    for h in (None, ordinary):                                                                           # no login, or an ordinary business: refused, nothing stored
        assert client.post("/api/master/advisor-keys", json={"key": PAIR}, headers=h or {}).status_code in (404, 401, 422)
    assert client.get("/api/advisor/alerts", headers=KEY).status_code == 404
    for bad in ("short", "has spaces " * 5, "x" * 200):
        assert client.post("/api/master/advisor-keys", json={"key": bad}, headers=master[1]).status_code == 422
    assert client.post("/api/master/advisor-keys", json={"key": PAIR}, headers=master[1]).json() == {"paired": True}
    assert client.post("/api/master/advisor-keys", json={"key": PAIR}, headers=master[1]).status_code == 200   # again: nothing changes
    assert client.get("/api/advisor/alerts", headers=KEY).status_code == 200
    assert client.get("/api/advisor/alerts", headers={"X-Advisor-Key": other}).status_code == 404
    assert client.get("/api/advisor/alerts", headers={"X-Advisor-Key": PAIR.upper()}).status_code == 404    # keys are case sensitive
    with SessionLocal() as db:                                                                           # only a hash is stored
        assert not db.query(AdvisorKey).filter(AdvisorKey.key_hash == PAIR).first() and db.query(AdvisorKey).filter(AdvisorKey.key_hash == key_hash(PAIR)).first()


def test_off_by_default_and_only_after_the_business_turns_it_on(client, master):
    ref = "lead-" + uuid.uuid4().hex[:6]
    tid, h, lic_id = licensed_business(client, master[1], ref)
    assert client.get("/api/tenants/me", headers=h).json()["share_alerts_with_advisor"] is False
    raise_alert(tid, "Westlands sales are down 15%")
    assert not [a for a in feed(client) if a["ref"] == ref]
    assert client.patch("/api/tenants/me", json={"share_alerts_with_advisor": True}, headers=h).json()["share_alerts_with_advisor"] is True
    got = [a for a in feed(client) if a["ref"] == ref]
    assert len(got) == 1 and got[0]["headline"] == "Westlands sales are down 15%" and got[0]["severity"] == "high" and got[0]["business"]
    assert set(got[0]) == {"id", "ref", "business", "severity", "headline", "at"}            # nothing else leaves: no details, evidence or figures
    assert "private detail" not in str(got)
    client.patch("/api/tenants/me", json={"share_alerts_with_advisor": False}, headers=h)    # switched off again: gone at once
    assert not [a for a in feed(client) if a["ref"] == ref]


def test_only_serious_open_alerts_of_opted_in_licensed_businesses(client, master):
    ref = "lead-" + uuid.uuid4().hex[:6]
    tid, h, lic_id = licensed_business(client, master[1], ref)
    client.patch("/api/tenants/me", json={"share_alerts_with_advisor": True}, headers=h)
    raise_alert(tid, "serious one", AlertSeverity.critical)
    raise_alert(tid, "just medium", AlertSeverity.medium)
    raise_alert(tid, "good news", AlertSeverity.opportunity)
    raise_alert(tid, "already solved", AlertSeverity.high, AlertState.resolved)
    raise_alert(tid, "dismissed", AlertSeverity.high, AlertState.dismissed)
    assert [a["headline"] for a in feed(client) if a["ref"] == ref] == ["serious one"]


def test_a_licence_without_a_lead_reference_is_never_shared_even_if_switched_on(client, master):
    tid, h, lic_id = licensed_business(client, master[1], None)
    client.patch("/api/tenants/me", json={"share_alerts_with_advisor": True}, headers=h)
    raise_alert(tid, "unreferenced")
    assert "unreferenced" not in str(feed(client))


def test_since_returns_only_newer_alerts_and_bad_dates_are_refused(client, master):
    ref = "lead-" + uuid.uuid4().hex[:6]
    tid, h, lic_id = licensed_business(client, master[1], ref)
    client.patch("/api/tenants/me", json={"share_alerts_with_advisor": True}, headers=h)
    raise_alert(tid, "first")
    first = [a for a in feed(client) if a["ref"] == ref]
    assert len(first) == 1
    assert not [a for a in feed(client, since=first[0]["at"]) if a["ref"] == ref]
    raise_alert(tid, "second")
    assert [a["headline"] for a in feed(client, since=first[0]["at"]) if a["ref"] == ref] == ["second"]
    feed(client)
    assert client.get("/api/advisor/alerts", params={"since": "yesterday"}, headers=KEY).status_code == 400


def test_a_bad_switch_value_is_refused_and_a_revoked_licence_is_not_shared(client, master):
    ref = "lead-" + uuid.uuid4().hex[:6]
    tid, h, lic_id = licensed_business(client, master[1], ref)
    client.patch("/api/tenants/me", json={"share_alerts_with_advisor": True}, headers=h)
    assert client.patch("/api/tenants/me", json={"share_alerts_with_advisor": None}, headers=h).status_code == 400
    raise_alert(tid, "serious")
    assert [a for a in feed(client) if a["ref"] == ref]
    assert client.post(f"/api/master/licences/{lic_id}/revoke", json={"reason": "test"}, headers=master[1]).status_code == 200
    assert not [a for a in feed(client) if a["ref"] == ref]


def licences(client):
    with SessionLocal() as db:
        register_key(db, PAIR)
    r = client.get("/api/advisor/licences", headers=KEY)
    assert r.status_code == 200, r.text
    return r.json()


def pay_through(lic_id, days):
    from datetime import timedelta
    from app.core.clock import utcnow
    from app.models.licence import Licence
    with SessionLocal() as db:
        db.query(Licence).filter(Licence.id == lic_id).update({"paid_through": utcnow() + timedelta(days=days)})
        db.commit()


def test_the_licence_feed_lists_only_paid_licences_that_need_a_renewal_conversation_and_only_with_the_key(client, master):
    assert client.get("/api/advisor/licences").status_code == 404                                   # no key: it does not exist
    assert client.get("/api/advisor/licences", headers={"X-Advisor-Key": "x" * 64}).status_code == 404   # an unpaired key
    ref = "lead-" + uuid.uuid4().hex[:6]
    tid, h, lic_id = licensed_business(client, master[1], ref)
    mine = lambda: [x for x in licences(client)["licences"] if x["ref"] == ref]
    pay_through(lic_id, 30); assert not mine()                                                      # a month left: nothing to say yet
    pay_through(lic_id, 5);  g = mine(); assert len(g) == 1 and g[0]["stage"] == "expiring" and g[0]["days_left"] == 5
    pay_through(lic_id, -2); g = mine(); assert g[0]["stage"] == "grace" and g[0]["grace_days_left"] == 3     # inside the 5 free days
    pay_through(lic_id, -10); g = mine(); assert g[0]["stage"] == "read_only"                         # past grace: view-only
    assert set(g[0]) == {"ref", "business", "stage", "expires", "days_left", "grace_days_left"}      # nothing else leaves
    assert licences(client)["grace_days"] == 5
    assert client.post(f"/api/master/licences/{lic_id}/revoke", json={"reason": "test"}, headers=master[1]).status_code == 200
    assert not mine()                                                                                 # revoked is not a renewal
    other_tid, other_h, other_id = licensed_business(client, master[1], None)                         # not issued from a lead: not listed
    pay_through(other_id, 2)
    assert not [x for x in licences(client)["licences"] if x["business"] == client.get("/api/tenants/me", headers=other_h).json()["name"]]


def quiet(client):
    with SessionLocal() as db:
        register_key(db, PAIR)
    r = client.get("/api/advisor/quiet", headers=KEY)
    assert r.status_code == 200, r.text
    return r.json()


def record(tenant_id, days_ago):
    """One business record `days_ago` days back (negative = in the future)."""
    from datetime import timedelta
    from app.core.clock import utcnow
    from app.models.core import BusinessEvent, Connector
    with SessionLocal() as db:
        c = db.query(Connector).filter(Connector.tenant_id == tenant_id).first()
        if not c:
            c = Connector(tenant_id=tenant_id, name="Books", connector_type="file", is_active=True); db.add(c); db.commit()
        db.add(BusinessEvent(tenant_id=tenant_id, connector_id=c.id, source="t", entity="sale", event_type="sale.x", timestamp=utcnow() - timedelta(days=days_ago),
                             amount=100, quantity=1, validation_status="validated"))
        db.commit()


def age_licence(lic_id, days):
    from datetime import timedelta
    from app.core.clock import utcnow
    from app.models.licence import Licence
    with SessionLocal() as db:
        db.query(Licence).filter(Licence.id == lic_id).update({"redeemed_at": utcnow() - timedelta(days=days), "paid_through": utcnow() + timedelta(days=20)})
        db.commit()


def test_the_quiet_list_needs_the_pairing_the_switch_and_a_real_silence_and_shows_no_business_data(client, master):
    assert client.get("/api/advisor/quiet").status_code == 404                                       # no key: it does not exist
    ref = "lead-" + uuid.uuid4().hex[:6]
    tid, h, lic_id = licensed_business(client, master[1], ref)
    mine = lambda: [x for x in quiet(client)["quiet"] if x["ref"] == ref]
    age_licence(lic_id, 40)
    assert not mine()                                                                                  # the business has not agreed to share: nothing
    client.patch("/api/tenants/me", json={"share_alerts_with_advisor": True}, headers=h)
    g = mine(); assert len(g) == 1 and g[0]["reason"] == "never_started" and g[0]["days_quiet"] in (39, 40)   # paid, set up long ago, never sent anything
    age_licence(lic_id, 5); assert not mine()                                                          # set up this week: not quiet yet
    age_licence(lic_id, 40)
    record(tid, 3); assert not mine()                                                                  # recorded something three days ago: fine
    record(tid, -5); assert not mine()
    from app.models.core import BusinessEvent
    with SessionLocal() as db:
        db.query(BusinessEvent).filter(BusinessEvent.tenant_id == tid).delete(); db.commit()
    record(tid, 20)
    record(tid, -5)                                                                                    # a future-dated record must not hide the silence
    g = mine(); assert len(g) == 1 and g[0]["reason"] == "stopped" and g[0]["days_quiet"] in (19, 20)
    assert set(g[0]) == {"ref", "business", "reason", "since", "days_quiet"}                          # nothing about what was recorded
    assert quiet(client)["quiet_days"] == 14
    client.patch("/api/tenants/me", json={"share_alerts_with_advisor": False}, headers=h); assert not mine()    # the business can stop it at any moment
    client.patch("/api/tenants/me", json={"share_alerts_with_advisor": True}, headers=h)
    pay_through(lic_id, -10); assert not mine()                                                        # read-only: left to the renewal feed
    pay_through(lic_id, 20)
    assert client.post(f"/api/master/licences/{lic_id}/revoke", json={"reason": "test"}, headers=master[1]).status_code == 200
    assert not mine()
