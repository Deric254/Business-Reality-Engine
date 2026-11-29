"""Shared test setup. Requires a reachable Postgres at DATABASE_URL with
migrations applied (`alembic upgrade head`). Each test run creates its own
uniquely-named tenants, so runs don't collide with each other or real data."""
import os
import uuid

os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/business_reality")
os.environ["API_KEY"] = "test-service-key"
os.environ["ADMIN_API_KEY"] = "test-admin-key"
os.environ["JWT_SECRET_KEY"] = "test-jwt-secret-test-jwt-secret-1234"
os.environ.setdefault("CONNECTOR_ENCRYPTION_KEY", "kP0kQ0dQ5oJ3m3t0m1o5nB0Zl8m0Y3cQe0n8q9mWk7U=")
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["DETECT_AFTER_INGEST"] = "false"       # tests run detection themselves; a test that wants the background run turns this on
os.environ.pop("REDIS_URL", None)

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core.db import SessionLocal
from app.models.core import Tenant


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def _make_tenant(name):
    db = SessionLocal()
    try:
        t = Tenant(name=f"{name}-{uuid.uuid4().hex[:8]}")
        db.add(t); db.commit(); db.refresh(t)
        return t.id
    finally:
        db.close()


@pytest.fixture()
def tenant_a():
    return _make_tenant("A")


@pytest.fixture()
def tenant_b():
    return _make_tenant("B")


ADMIN = {"x-admin-key": "test-admin-key"}
SERVICE = {"x-api-key": "test-service-key"}


def register(client, tenant_id, role="owner", email=None, password="correct-horse-1"):
    email = email or f"{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/auth/register", json={"tenant_id": tenant_id, "email": email, "password": password, "role": role}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return email, password, r.json()


def bearer(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


@pytest.fixture(autouse=True)
def _reset_in_memory_limiters():
    """Limiters are process-global; reset so one test's calls never throttle another's.
    (Throttling itself is covered by tests/test_rate_limits.py.)"""
    from app.core import rate_limit as rl
    for lim in (rl.general_limiter, rl.webhook_limiter, rl.agent_limiter, rl.auth_limiter):
        if hasattr(lim, "_state"):
            lim._state.clear()
    from app.core import kv
    kv._reset_for_tests()          # lockout counters / revocation entries are process-global too
    yield


# Skips that depend on the day or on what is installed, by design; any other skip means something the tests need is missing.
_EXPECTED_SKIPS = ("on the 1st there is no complete day", "is installed here")


def pytest_sessionfinish(session, exitstatus):
    """The CI sets REQUIRE_NO_SKIPS=1. A test file whose dependency is missing is skipped without any failure (a missing package once
    silently switched off 8 test files), so there an unexpected skip fails the run. Everywhere else this does nothing."""
    if os.environ.get("REQUIRE_NO_SKIPS") != "1":
        return
    tr = session.config.pluginmanager.get_plugin("terminalreporter")
    unexpected = [r for r in (tr.stats.get("skipped", []) if tr else []) if not any(w in str(r.longrepr[-1]) for w in _EXPECTED_SKIPS)]
    if unexpected:
        tr.write_line(f"REQUIRE_NO_SKIPS: {len(unexpected)} unexpected skip(s), something the tests need is missing:", red=True)
        for r in unexpected[:20]:
            tr.write_line(f"  {r.nodeid or r.location[0]}: {r.longrepr[-1]}", red=True)
        session.exitstatus = 1
