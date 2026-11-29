"""When the database is busy the API answers 503 + Retry-After at once (safe to repeat: no transaction was begun); every other database
failure is still a plain 500, and a pool wait is bounded by DB_POOL_TIMEOUT."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.pool import QueuePool

from app.main import app


@pytest.fixture()
def boom(client):
    """Makes GET /__boom raise whatever `boom.exc` is, through the real app and its real exception handlers."""
    state = {}

    def route():
        raise state["exc"]
    app.router.add_api_route("/__boom", route, methods=["GET"])
    yield state, client
    app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", "") != "/__boom"]


def _op(msg):
    return OperationalError("SELECT 1", {}, Exception(msg))


def test_a_real_pool_wait_is_bounded_and_becomes_a_503_with_retry_after(boom, tmp_path):
    e = create_engine(f"sqlite:///{tmp_path / 'p.db'}", poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=0.2)
    held = e.connect()                                  # the only connection is taken
    try:
        with pytest.raises(PoolTimeout) as caught:
            e.connect()                                 # the next caller waits 0.2 s, then is refused (not 30 s)
    finally:
        held.close()
    state, client = boom
    state["exc"] = caught.value
    r = client.get("/__boom")
    assert r.status_code == 503 and r.headers["retry-after"] == "5" and r.json() == {"detail": "Server busy, try again shortly"}


def test_a_full_database_server_is_a_503_too(boom):
    state, client = boom
    state["exc"] = _op('connection to server failed: FATAL:  sorry, too many clients already')
    r = client.get("/__boom")
    assert r.status_code == 503 and r.headers["retry-after"] == "5"


def test_every_other_database_failure_is_unchanged(boom):
    state, client = boom
    state["exc"] = _op("deadlock detected")
    assert client.get("/__boom").status_code == 500 and client.get("/__boom").json() == {"detail": "Internal error"}
    state["exc"] = SQLAlchemyError("something else")
    assert client.get("/__boom").status_code == 500
    state["exc"] = IntegrityError("INSERT", {}, Exception("duplicate"))
    assert client.get("/__boom").status_code == 409


def test_the_wait_for_a_connection_is_configured_and_applied():
    from app.core.config import get_settings
    from app.core.db import engine
    assert get_settings().DB_POOL_TIMEOUT == 10 and engine.pool.timeout() == 10
