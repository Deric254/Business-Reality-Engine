"""CI smoke test of the running API under load: makes a business, then for a few seconds many clients read and ingest at once.
Any error fails it (a non-200 answer, a dropped connection, a timeout); speed is not judged here, because a shared CI machine varies.
    python scripts/ci_load_smoke.py BASE_URL ADMIN_KEY SERVICE_KEY [seconds] [clients]"""
import asyncio
import datetime as dt
import sys
import time
import uuid

import httpx

base, admin_key, service_key = sys.argv[1:4]
secs = int(sys.argv[4]) if len(sys.argv) > 4 else 15
clients = int(sys.argv[5]) if len(sys.argv) > 5 else 32


async def main() -> int:
    async with httpx.AsyncClient(base_url=base, timeout=30, limits=httpx.Limits(max_connections=clients)) as c:
        for _ in range(60):                                     # the server needs a moment to start
            try:
                if (await c.get("/api/health/")).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            await asyncio.sleep(1)
        else:
            print("FAIL: the server did not come up")
            return 1
        email, pw = f"smoke-{uuid.uuid4().hex[:8]}@example.com", f"pw-{uuid.uuid4().hex}"
        r = await c.post("/api/system/tenants", headers={"x-admin-key": admin_key}, json={"name": "Smoke", "owner_email": email, "owner_password": pw})
        r.raise_for_status()
        tenant = r.json()["id"]
        token = (await c.post("/api/auth/login", json={"email": email, "password": pw})).json()["access_token"]
        auth = {"Authorization": f"Bearer {token}"}
        conn = (await c.post("/api/connectors/", headers=auth, json={"tenant_id": tenant, "name": "smoke", "connector_type": "api", "config": {}})).json()["id"]
        ts = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat()
        sent, problems, end = [0], {}, time.time() + secs

        async def worker(n: int) -> None:
            i = 0
            while time.time() < end:
                i += 1
                try:
                    if (i + n) % 4 == 0:
                        batch = [{"tenant_id": tenant, "connector_id": conn, "source": "smoke", "entity": "sale", "entity_id": uuid.uuid4().hex,
                                  "event_type": "sale", "timestamp": ts, "amount": 10.0, "customer_id": f"c{k % 50}"} for k in range(20)]
                        r = await c.post("/api/events/ingest/batch", json=batch, headers={"x-api-key": service_key})
                    else:
                        r = await c.get(f"/api/questions/kpis?tenant_id={tenant}" if (i + n) % 4 == 1 else f"/api/alerts/?tenant_id={tenant}", headers=auth)
                    sent[0] += 1
                    if r.status_code != 200:
                        problems[r.status_code] = problems.get(r.status_code, 0) + 1
                except httpx.TransportError as e:
                    problems[type(e).__name__] = problems.get(type(e).__name__, 0) + 1

        await asyncio.gather(*[worker(n) for n in range(clients)])
        print(f"{sent[0]} requests from {clients} clients in {secs}s, problems: {problems or 'none'}")
        return 1 if problems or sent[0] < clients else 0


sys.exit(asyncio.run(main()))
