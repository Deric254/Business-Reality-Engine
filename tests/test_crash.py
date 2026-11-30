"""A server failure is never silent and never leaks: a clean answer with the request id, one short throttled alert, no business data in it."""
import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.core import crash
from app.core.config import get_settings
from app.main import app

router = APIRouter()


@router.get("/api/__boom")
def _boom():
    raise RuntimeError("secret customer data: Jane Doe, KES 90,000")


@pytest.fixture()
def boom_client():
    app.include_router(router)
    crash._last_sent.clear()
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", "") != "/api/__boom"]


@pytest.fixture()
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(crash, "_post", lambda url, message: calls.append((url, message)))
    monkeypatch.setattr(get_settings(), "ERROR_WEBHOOK_URL", "https://hooks.example/abc", raising=False)
    return calls


def _flush():
    import time
    time.sleep(0.3)           # the alert is sent from a background thread; give it a moment to run


def test_an_unexpected_failure_is_a_clean_500_that_carries_the_request_id_and_leaks_nothing(boom_client):
    r = boom_client.get("/api/__boom", headers={"X-Request-ID": "trace-crash-0001"})
    assert r.status_code == 500
    assert r.headers["X-Request-ID"] == "trace-crash-0001"
    assert r.json() == {"detail": "Internal error", "request_id": "trace-crash-0001"}
    assert "Jane" not in r.text and "RuntimeError" not in r.text


def test_the_alert_names_the_request_but_never_includes_the_error_text(boom_client, sent):
    boom_client.get("/api/__boom?tenant=abc&secret=1", headers={"X-Request-ID": "trace-crash-0002"})
    _flush()
    assert len(sent) == 1
    url, message = sent[0]
    assert url == "https://hooks.example/abc"
    assert "RuntimeError" in message and "GET /api/__boom" in message and "trace-crash-0002" in message
    assert "Jane" not in message and "90,000" not in message and "secret=1" not in message and "tenant=abc" not in message


def test_the_same_failure_is_throttled_to_one_alert(boom_client, sent):
    for _ in range(4):
        assert boom_client.get("/api/__boom").status_code == 500
    _flush()
    assert len(sent) == 1


def test_no_alert_is_sent_when_no_webhook_is_set_or_it_is_not_a_web_address(boom_client, monkeypatch):
    calls = []
    monkeypatch.setattr(crash, "_post", lambda url, message: calls.append(message))
    for value in ("", "   ", "ftp://nope", "not a url"):
        monkeypatch.setattr(get_settings(), "ERROR_WEBHOOK_URL", value, raising=False)
        crash._last_sent.clear()
        assert boom_client.get("/api/__boom").status_code == 500
    _flush()
    assert calls == []


def test_a_broken_alert_channel_cannot_make_the_failure_worse(monkeypatch):
    import httpx
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("down")))
    crash._post("https://hooks.example/abc", "message")          # must return quietly
