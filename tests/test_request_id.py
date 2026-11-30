def test_every_answer_carries_a_request_id_and_a_safe_supplied_one_is_kept(client):
    r = client.get("/api/health")
    assert len(r.headers["X-Request-ID"]) == 16
    assert client.get("/api/health", headers={"X-Request-ID": "trace-abc12345"}).headers["X-Request-ID"] == "trace-abc12345"


def test_an_unsafe_supplied_request_id_is_replaced_so_it_cannot_inject_into_the_logs(client):
    for bad in ("short", "has space in it 123", "x" * 65, "ok12345678%0aFAKE LOG LINE"):
        got = client.get("/api/health", headers={"X-Request-ID": bad}).headers["X-Request-ID"]
        assert got != bad and len(got) == 16


def test_the_request_id_is_printed_on_log_lines_for_that_request():
    import io, logging
    from app.core import request_id
    request_id.install_log_field()
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(logging.Formatter("[%(request_id)s] %(message)s"))
    log = logging.getLogger("rid_probe"); log.addHandler(handler); log.setLevel(logging.INFO); log.propagate = False
    try:
        log.info("outside any request")
        token = request_id.current.set("trace-log-9999")
        log.info("inside a request")
        request_id.current.reset(token)
    finally:
        log.removeHandler(handler)
    assert buf.getvalue().splitlines() == ["[-] outside any request", "[trace-log-9999] inside a request"]
