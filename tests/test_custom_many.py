"""A business may have more than one system of its own (a shop program and a separate accounts file, say): each one is its own connection,
found, reviewed, confirmed, synced and verified on its own, and none of them disturbs another."""
import sqlite3

import pytest

import app.api.agent as agent_api
from tests.test_custom_system import shop_db, tables
from tests.test_local_systems import Bridge, Rig, S, PROFILES


def second_db(tmp):
    d = tmp / "accounts"
    d.mkdir()
    con = sqlite3.connect(d / "books.db")
    con.execute("CREATE TABLE tbl_sales (sale_no INTEGER PRIMARY KEY, sale_date TEXT, grand_total REAL, client TEXT)")
    con.execute("CREATE TABLE supplier_bills (bill_id INTEGER PRIMARY KEY, paid_on TEXT, amount REAL)")
    con.executemany("INSERT INTO tbl_sales (sale_date, grand_total, client) VALUES (?,?,?)", [("2026-04-01", 5000, "Kamau"), ("2026-04-02", 700, "Njeri"), ("2026-04-03", 90, "Atieno")])
    con.executemany("INSERT INTO supplier_bills (paid_on, amount) VALUES (?,?)", [("2026-04-01", 2500)])
    con.execute("CREATE TABLE staff (id INTEGER PRIMARY KEY, name TEXT)")
    con.executemany("INSERT INTO staff (name) VALUES (?)", [("Ann" * 30,)] * 800)      # large enough to be taken for a real database, not a scrap file
    con.commit()
    con.close()
    return d


@pytest.fixture()
def rig(client, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_api, "get_provider", lambda db, t: None)
    return Rig(client, tmp_path, "custom", shop_db)


def rows(client, r):
    return client.get(f"/api/agent/?tenant_id={r.tenant}", headers=r.h).json()


def add_second(client, r, tmp_path):
    out = client.post("/api/agent/connect", json={"tenant_id": r.tenant, "systems": ["custom:new"]}, headers=r.h)
    assert out.status_code == 200, out.text
    code = S.decode_codes(out.json()["code"])[0]
    entry = {"system": "custom", "connector_id": code["connector_id"], "token": code["token"], "path": str(second_db(tmp_path)), "name": code.get("name")}
    run = S.SystemRunner(r.cfg, entry, PROFILES["custom"], S.StateDB(str(tmp_path / "state2.db")), Bridge(r.client, code["connector_id"], code["token"]), log=lambda *a: None)
    return code, entry, run


def confirm(client, r, cid, path, tabs):
    prop = client.post(f"/api/agent/{cid}/discovery/propose?tenant_id={r.tenant}", json={"path": path}, headers=r.h)
    assert prop.status_code == 200, prop.text
    done = client.post(f"/api/agent/{cid}/discovery/confirm?tenant_id={r.tenant}", json={"path": path, "tables": tabs, "business": {"kind": "Shop"}}, headers=r.h)
    assert done.status_code == 200, done.text


def test_a_second_system_of_their_own_is_a_second_connection_with_its_own_name_and_code(client, rig, tmp_path):
    before = rows(client, rig)
    assert [x["key"] for x in before if x["system"] == "custom"] == ["custom", "custom:new"]            # one connected, and the way to add another
    code, entry, _ = add_second(client, rig, tmp_path)
    assert code["connector_id"] != rig.cid and code["name"] == "Your own system (2)" and code["system"] == "custom"
    mine = [x for x in rows(client, rig) if x["system"] == "custom"]
    assert [x["key"] for x in mine] == ["custom", f"custom:{code['connector_id']}", "custom:new"]
    assert [x["connected"] for x in mine] == [True, True, False]
    assert [x["label"] for x in mine] == ["Your own system", "Your own system (2)", "Another system of your own"]
    assert mine[1]["connector_id"] == code["connector_id"] and mine[0]["connector_id"] == rig.cid


def test_a_fresh_code_replaces_only_the_one_asked_for(client, rig, tmp_path):
    code, _, _ = add_second(client, rig, tmp_path)
    again = client.post("/api/agent/connect", json={"tenant_id": rig.tenant, "systems": [f"custom:{code['connector_id']}"]}, headers=rig.h)
    new = S.decode_codes(again.json()["code"])[0]
    assert new["connector_id"] == code["connector_id"] and new["token"] != code["token"] and new["name"] == "Your own system (2)"
    old = client.post(f"/api/agent/{code['connector_id']}/heartbeat", json={}, headers={"Authorization": f"Bearer {code['token']}"})
    assert old.status_code in (401, 403, 404)                                     # the old code stops working at once
    ok = client.post(f"/api/agent/{rig.cid}/heartbeat", json={"agent": {}, "profile": {}, "status": {}}, headers={"Authorization": f"Bearer {rig.code['token']}"})
    assert ok.status_code == 200                                              # the first system's code is untouched
    plain = S.decode_codes(client.post("/api/agent/connect", json={"tenant_id": rig.tenant, "system": "custom"}, headers=rig.h).json()["code"])[0]
    assert plain["connector_id"] == rig.cid                                   # "custom" alone still means the first one


def test_only_a_system_of_their_own_can_be_added_again_and_nobody_can_name_another_business_connector(client, rig, tmp_path):
    for bad in ("imara:new", "smepro:new", "nonsense:new", "custom:no-such-connector"):
        r = client.post("/api/agent/connect", json={"tenant_id": rig.tenant, "systems": [bad]}, headers=rig.h)
        assert r.status_code in (400, 404), bad
    from tests.test_block_c import make_owner
    other, other_h = make_owner(client, "custom")
    theirs = [x for x in rows(client, type("R", (), {"tenant": other, "h": other_h})) if x["system"] == "custom" and x["connected"]]
    assert theirs == []
    r = client.post("/api/agent/connect", json={"tenant_id": other, "systems": [f"custom:{rig.cid}"]}, headers=other_h)
    assert r.status_code == 404                                               # another business's connection cannot be reissued
    assert len([x for x in rows(client, rig) if x["connected"] and x["system"] == "custom"]) == 1


def test_each_system_is_read_confirmed_and_counted_on_its_own(client, rig, tmp_path):
    rig.runner.tick()
    confirm(client, rig, rig.cid, str(rig.db_path / "duka.db"), tables())
    rig.runner.heartbeat(); rig.tick(2)
    code, entry, run = add_second(client, rig, tmp_path)
    run.tick()
    got = [x for x in rows(client, rig) if x.get("connector_id") == code["connector_id"]][0]
    assert got["state"] == "needs_mapping", got["detail"]
    confirm(client, rig, code["connector_id"], str(second_db_path(tmp_path)), tables())
    run.heartbeat()
    for _ in range(2):
        run.last_pass_at = 0
        run.tick()
    mine = {x["connector_id"]: x for x in rows(client, rig) if x["connected"] and x["system"] == "custom"}
    assert mine[rig.cid]["state"] == "connected" and mine[rig.cid]["in_sync"] and mine[rig.cid]["records"] == 4
    assert mine[code["connector_id"]]["state"] == "connected" and mine[code["connector_id"]]["in_sync"] and mine[code["connector_id"]]["records"] == 4
    assert rig.amounts("sale") == {"sale_tbl_sales:1": 1200.5, "sale_tbl_sales:2": 300.0}              # the first one's records are exactly as before
    check = client.get(f"/api/business/data-check?tenant_id={rig.tenant}", headers=rig.h).json()
    counted = {s["name"]: s["counted"] for s in check["sources"]}
    assert counted == {"Your own system": 4, "Your own system (2)": 4}
    gone = client.delete(f"/api/agent/{code['connector_id']}?tenant_id={rig.tenant}", headers=rig.h)
    assert gone.status_code == 200
    assert [x["connected"] for x in rows(client, rig) if x["system"] == "custom"] == [True, False]
    assert rig.amounts("sale") == {"sale_tbl_sales:1": 1200.5, "sale_tbl_sales:2": 300.0}              # removing one leaves the other untouched


def second_db_path(tmp_path):
    return tmp_path / "accounts" / "books.db"


def test_the_helper_app_keeps_both_when_codes_arrive_and_removes_only_the_one_asked_for():
    cfg = {"systems": []}
    import base64
    import json

    def code(cid, system="custom", name=None):
        e = {"c": cid, "t": f"t-{cid}", "s": system, **({"n": name} if name else {})}
        return "bre1." + base64.urlsafe_b64encode(json.dumps({"u": "https://engine.example", **e}).encode()).decode().rstrip("=")

    for c in (code("c1", name="Your own system"), code("c2", name="Your own system (2)"), code("i1", "imara")):
        cfg = S.add_system(cfg, c, PROFILES)
    assert [(e["connector_id"], e.get("name")) for e in cfg["systems"]] == [("c1", "Your own system"), ("c2", "Your own system (2)"), ("i1", None)]
    cfg = S.add_system(cfg, code("c2", name="Your own system (2)"), PROFILES)                # the same connection again: replaced, not doubled
    assert [e["connector_id"] for e in cfg["systems"]] == ["c1", "i1", "c2"]
    assert next(e for e in cfg["systems"] if e["connector_id"] == "c2")["token"] == "t-c2"
    cfg = S.add_system(cfg, code("i2", "imara"), PROFILES)                                  # a known system is still one connection
    assert [e["connector_id"] for e in cfg["systems"] if e["system"] == "imara"] == ["i2"]
