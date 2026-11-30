import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from app.core import crash, licensing, request_id
from app.core.config import get_settings
from app.core.auth import require_admin_key
from app.core.scheduler import start_scheduler, stop_scheduler
from app.core.keepalive import start_keepalive, stop_keepalive
from app.spa import mount_spa, SPA_CSP
from app.core.rate_limit import RateLimitMiddleware
from app.api import health, connectors, events, alerts, entities, detection, coverage, cases, questions, tenants, forecasting, simulation, webhooks, agent as agent_api, system, auth, notifications, monitoring, audit as audit_api, users, business, accuracy as accuracy_api, capture, ai as ai_api, master as master_api, live as live_api, goals as goals_api, demo as demo_api, ecosystem as ecosystem_api, advisor_feed as advisor_feed_api, payment_proof as payment_proof_api

# Without this, every logger.info() call in the app is silently dropped —
# Python's root logger defaults to WARNING with no handler configured.
# Only logger.error()/warning() calls were ever visible before this;
# caught while trying to confirm the scheduler actually started and
# seeing nothing in the log despite the code running correctly.
request_id.install_log_field()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] [%(request_id)s] %(message)s")

logger = logging.getLogger("business_reality_engine")
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.core.autoprovision import provision_owner_if_empty
    provision_owner_if_empty()
    if settings.SCHEDULER_ENABLED:
        start_scheduler(settings.DETECTION_INTERVAL_MINUTES)
    else:
        logger.info("Scheduler disabled via SCHEDULER_ENABLED=false")
    start_keepalive(settings.KEEPALIVE_URL, settings.KEEPALIVE_MINUTES)
    yield
    stop_keepalive()
    stop_scheduler()


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)

# Rate limiting (SECURITY.md item 3) — hand-rolled, not slowapi (see
# app/core/rate_limit.py for why). Applies to every route via this
# middleware; the webhook route adds a stricter per-connector check on
# top (see app/api/webhooks.py).
app.add_middleware(RateLimitMiddleware)

# Without this, a real browser silently blocks every request from the
# frontend's origin (localhost:5173 in dev) — curl doesn't enforce CORS,
# so this gap doesn't show up in any of the API testing done via curl
# throughout this build; only a real browser hits it.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# The web app and every JSON answer travel compressed: the script bundle is about 280 kB raw and 87 kB gzipped, which
# is the difference between a slow and a quick first load on a phone connection. Added last so it wraps everything.
@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Defence-in-depth headers on every response. The API serves JSON only, so the CSP forbids everything
    (the interactive docs pages need their own scripts and are exempted); credentials-bearing responses are never cached."""
    licensing.request_scope.set((request.method, request.url.path))      # lets the licence check tell a read from a write
    rid = request_id.new_id(request.headers.get(request_id.HEADER))
    request_id.current.set(rid)
    response = await call_next(request)
    h = response.headers
    h[request_id.HEADER] = rid
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    h.setdefault("Cross-Origin-Resource-Policy", "same-site")
    if request.url.path.startswith("/api"):
        h.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
    elif not request.url.path.startswith(("/docs", "/redoc", "/openapi.json", "/healthz")):
        h.setdefault("Content-Security-Policy", SPA_CSP)
    if request.url.path.startswith("/api/auth"):
        h.setdefault("Cache-Control", "no-store")
    if settings.ENV == "production":
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


app.add_middleware(GZipMiddleware, minimum_size=1024)       # last added = outermost, so every answer is compressed
# (the comment above on why: the script bundle is ~280 kB raw, ~87 kB gzipped; that is a slow versus quick first load on a phone)


@app.exception_handler(licensing.LicenceReadOnly)
async def handle_licence_read_only(request: Request, exc: licensing.LicenceReadOnly):
    # 403 as before for an overdue business, now with the licence block the web app reads to show the renewal notice.
    return JSONResponse(status_code=403, content={"detail": exc.detail, "error": exc.detail,
                                                  "licence": {"ok": False, "kind": "overdue", "read_only": True}})


@app.exception_handler(DataError)
async def handle_data_error(request: Request, exc: DataError):
    # e.g. malformed UUID/type sent by the client — client's fault, not a server failure.
    # Full detail goes to the log, never to the response body.
    logger.warning(f"DataError on {request.url.path}: {exc}")
    return JSONResponse(status_code=400, content={"detail": "Invalid request data"})


@app.exception_handler(IntegrityError)
async def handle_integrity_error(request: Request, exc: IntegrityError):
    logger.warning(f"IntegrityError on {request.url.path}: {exc}")
    return JSONResponse(status_code=409, content={"detail": "Request conflicts with existing data"})


def _busy():
    # No connection was obtained, so no transaction was begun and nothing is half-done: the same call is safe to repeat.
    return JSONResponse(status_code=503, content={"detail": "Server busy, try again shortly"}, headers={"Retry-After": "5"})


@app.exception_handler(PoolTimeout)
async def handle_pool_timeout(request: Request, exc: PoolTimeout):
    # Every pooled connection stayed busy for DB_POOL_TIMEOUT seconds. Refuse now instead of letting requests queue up and time out.
    logger.warning(f"Database pool busy on {request.url.path}: {exc}")
    return _busy()


@app.exception_handler(OperationalError)
async def handle_operational_error(request: Request, exc: OperationalError):
    # The server refusing a new connection because it is full is the same "busy" case; any other operational error stays a 500.
    if "too many clients" in str(exc).lower():
        logger.warning(f"Database server full on {request.url.path}: {exc}")
        return _busy()
    return await handle_db_error(request, exc)


@app.exception_handler(SQLAlchemyError)
async def handle_db_error(request: Request, exc: SQLAlchemyError):
    # Catch-all for anything else DB-related — never leak internals (Section 48).
    logger.error(f"Unhandled DB error on {request.url.path}: {exc}")
    crash.notify(request, exc)
    return JSONResponse(status_code=500, content={"detail": "Internal error"})


app.add_exception_handler(Exception, crash.handle_unexpected)       # anything no handler above claimed: still a clean answer with the request id

# Auth model: user-facing routers enforce a per-tenant JWT inside each
# handler (authorize_tenant). The shared service key is accepted ONLY by
# /api/events (machine ingestion). /api/auth/login+refresh are public
# (throttled); register needs the admin key or a tenant owner token.
# /api/system needs the admin key. Webhooks use per-connector tokens.
app.include_router(health.router, prefix="/api/health", tags=["health"])
app.include_router(ecosystem_api.router, prefix="/api/ecosystem", tags=["ecosystem"])   # public, secret-free capability card
app.include_router(advisor_feed_api.router, prefix="/api/advisor", tags=["advisor"])   # key-protected; absent until the owner's CRM has paired
app.include_router(
    connectors.router, prefix="/api/connectors", tags=["connectors"],
)
app.include_router(
    events.router, prefix="/api/events", tags=["events"],
)
app.include_router(
    alerts.router, prefix="/api/alerts", tags=["alerts"],
)
app.include_router(
    entities.router, prefix="/api/entities", tags=["entities"],
)
app.include_router(
    detection.router, prefix="/api/detection", tags=["detection"],
)
app.include_router(
    coverage.router, prefix="/api/coverage", tags=["coverage"],
)
app.include_router(
    cases.router, prefix="/api/cases", tags=["cases"],
)
app.include_router(
    questions.router, prefix="/api/questions", tags=["questions"],
)
app.include_router(
    tenants.router, prefix="/api/tenants", tags=["tenants"],
)
app.include_router(
    forecasting.router, prefix="/api/forecast", tags=["forecast"],
)
app.include_router(
    simulation.router, prefix="/api/simulate", tags=["simulate"],
)
# Deliberately NOT behind require_api_key — external systems calling this
# don't have our service key. Auth is the per-connector token in the URL
# itself, verified inside the handler (see app/api/webhooks.py).
app.include_router(notifications.router, prefix="/api/notifications", tags=["notifications"])
app.include_router(monitoring.router, prefix="/api/monitoring", tags=["monitoring"])
app.include_router(webhooks.router, prefix="/api/webhooks", tags=["webhooks"])
# The local agent authenticates with its connector's token (verified in the handler); people use their sign-in.
app.include_router(agent_api.router, prefix="/api/agent", tags=["agent"])
app.include_router(
    system.router, prefix="/api/system", tags=["system"],
    dependencies=[Depends(require_admin_key)],
)
app.include_router(
    auth.router, prefix="/api/auth", tags=["auth"],
)
app.include_router(audit_api.router, prefix="/api/audit", tags=["audit"])
app.include_router(ai_api.router, prefix="/api/ai", tags=["ai"])
app.include_router(users.router, prefix="/api/users", tags=["users"])


@app.get("/healthz", include_in_schema=False)
def healthz():
    """Liveness only: no database call. A sleeping/slow database must never make the host think the service is dead and
    restart it (/api/health/ is the deep check). Point the host's health check and any uptime monitor here."""
    return {"status": "ok"}
app.include_router(business.router, prefix="/api/business", tags=["business"])
app.include_router(master_api.router, prefix="/api/master", tags=["master"])
app.include_router(master_api.public, prefix="/api/licences", tags=["licences"])
app.include_router(payment_proof_api.router, prefix="/api/payment-proof", tags=["licences"])   # public: an expired business must still be able to send its proof
app.include_router(accuracy_api.router, prefix="/api/accuracy", tags=["accuracy"])
app.include_router(capture.router, prefix="/api/capture", tags=["capture"])
app.include_router(live_api.router, prefix="/api/live", tags=["live"])
app.include_router(goals_api.router, prefix="/api/goals", tags=["goals"])
app.include_router(demo_api.router, prefix="/api/demo", tags=["demo"])

# Must be last: the catch-all route that serves the web app can only come after every API route.
if settings.SERVE_FRONTEND:
    if not mount_spa(app, settings.FRONTEND_DIST):
        @app.get("/")
        def root():
            return {"service": settings.APP_NAME, "status": "running"}
else:
    @app.get("/")
    def root():
        return {"service": settings.APP_NAME, "status": "running"}
