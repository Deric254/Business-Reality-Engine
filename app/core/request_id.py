"""A short id for every request, returned in the X-Request-ID header and printed on every log line written while it is handled.

When a user reports an error they can quote the id and the matching log lines are found at once. A caller may supply its own id
(for tracing through a proxy); it is used only if it is plain letters, digits, dashes or underscores, so a crafted header can never
inject text into the logs."""
import logging
import re
import uuid
from contextvars import ContextVar

HEADER = "X-Request-ID"
_SAFE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
current: ContextVar[str] = ContextVar("request_id", default="-")


def new_id(supplied: str | None) -> str:
    return supplied if supplied and _SAFE.match(supplied) else uuid.uuid4().hex[:16]


def install_log_field() -> None:
    """Make %(request_id)s available to every log format, in every logger, including ones outside the app."""
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = previous(*args, **kwargs)
        record.request_id = current.get()
        return record

    logging.setLogRecordFactory(factory)
