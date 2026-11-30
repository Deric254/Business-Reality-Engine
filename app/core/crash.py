"""What happens when the server itself fails (a 500): the caller gets a clean answer carrying the request id, the full detail goes to
the log, and, if ERROR_WEBHOOK_URL is set, the owner gets a short message so a failure is never silent.

The message holds only the request id, the method, the path (never the query string) and the kind of error. It never holds the error text,
because that can contain business data. Messages are throttled so one broken page cannot flood a channel, and sending can never make a
failing request any worse: it runs in the background and swallows its own errors. Works with any incoming-webhook URL (Slack, Discord,
Microsoft Teams, Mattermost and the like) because the message is sent under both the `text` and `content` keys."""
import logging
import threading
import time

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse

from app.core import request_id
from app.core.config import get_settings

logger = logging.getLogger("business_reality_engine")
THROTTLE_SECONDS = 300
_last_sent: dict[tuple[str, str], float] = {}
_lock = threading.Lock()


def _post(url: str, message: str) -> None:
    try:
        httpx.post(url, json={"text": message, "content": message}, timeout=5.0)
    except Exception as e:                                            # a broken alert channel must never be a second failure
        logger.warning("Could not send the error alert: %s", type(e).__name__)


def notify(request: Request, exc: BaseException) -> None:
    url = (get_settings().ERROR_WEBHOOK_URL or "").strip()
    if not url.startswith(("https://", "http://")):
        return
    key = (type(exc).__name__, request.url.path)
    now = time.monotonic()
    with _lock:
        if now - _last_sent.get(key, -THROTTLE_SECONDS) < THROTTLE_SECONDS:
            return
        _last_sent[key] = now
    message = f"Business Reality Engine: server error {type(exc).__name__} on {request.method} {request.url.path} (request {request_id.current.get()})"
    threading.Thread(target=_post, args=(url, message), daemon=True).start()


async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    rid = request_id.current.get()
    logger.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    notify(request, exc)
    # This runs outside the normal middleware, so the id header is set here for the one answer that would otherwise lack it.
    return JSONResponse(status_code=500, content={"detail": "Internal error", "request_id": rid}, headers={request_id.HEADER: rid})
