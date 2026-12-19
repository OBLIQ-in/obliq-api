from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from obliq_api.api.dashboard import router as dashboard_router
from obliq_api.api.health import router as health_router
from obliq_api.api.ui import router as ui_router
from obliq_api.api.v1.auth import router as auth_router
from obliq_api.api.v1.jobs import router as jobs_router
from obliq_api.api.v1.keys import router as keys_router
from obliq_api.api.v1.orgs import router as orgs_router
from obliq_api.config import get_settings
from obliq_api.dependencies import get_job_store, get_ocr_engine, get_rate_limiter
from obliq_api.exceptions import ObliqError
from obliq_api.logging_config import configure_logging
from obliq_api.middleware.request_id import RequestIdMiddleware
from obliq_api.observability import configure_telemetry
from obliq_api.schemas.common import ErrorDetail, ErrorResponse
from obliq_api.services.storage import cleanup_orphaned_temp_files

# Configure structured logging as early as possible so every log call
# (including those that fire during import) uses the right format.
configure_logging()

settings = get_settings()
log = structlog.get_logger(__name__)

OPENAPI_DESCRIPTION = """
High-throughput asynchronous HTTP OCR and document extraction service wrapping `obliq-ocr` (PyMuPDF + RapidOCR/ONNX).

## Authentication
- **OCR Job Endpoints (`/v1/jobs*`)**: Require a Bearer API key (`Authorization: Bearer obliq_live_...` or `obliq_internal_...`) with appropriate scope (`ocr:write` to submit, `ocr:read` to poll/fetch results).
- **Dashboard & Account Endpoints (`/v1/keys*`, `/v1/orgs*`, `/v1/dashboard*`, `/v1/auth/me`)**: Require a Bearer JWT access token obtained from `POST /v1/auth/login` or `POST /v1/auth/register`.

## Limits
- **Maximum upload size**: 50 MB (`MAX_UPLOAD_SIZE_MB`)
- **Maximum pages per job**: 200 pages (`MAX_PAGES_PER_JOB`)
- **Rate limits** (per organisation & per API key, internal keys exempt):
  - `60` requests / minute (`RATE_LIMIT_REQUESTS_PER_MINUTE`)
  - `120` pages / minute (`RATE_LIMIT_PAGES_PER_MINUTE`)
- **Supported file types** (verified by magic bytes): PDF, JPEG, PNG, TIFF, GIF, BMP, WebP.
- **Result retention**: Job results remain in Redis for 1 hour (`JOB_RESULT_TTL_SECONDS=3600`). Uploaded files are processed ephemerally and deleted immediately on completion, failure, or timeout.

## Credit Rules
- New organisations receive **10,000 starting credits** (`STARTING_CREDITS`).
- **1 credit = 1 page** (`CREDITS_PER_PAGE=1`).
- On `POST /v1/jobs`, credits are **reserved** atomically based on estimated page count (`Idempotency-Key` prevents duplicate reservations).
- On completion, the actual page count is **settled** and any over-reserved credits are refunded. On failure or timeout, the full reservation is **refunded**.
- Internal keys (`obliq_internal_...`) are exempt from credit deductions and rate limits.

## Standard Error Codes
All errors return the unified `ErrorResponse` envelope (`{"error": {"code", "message", "retryable", "details", "request_id"}}`):
- `401` `authentication_error` — Missing, expired, invalid, or revoked token/API key
- `402` `insufficient_credits` — Organisation credit balance is too low (`details.remaining_credits`)
- `403` `authorization_error` — Valid credentials lack the required scope or admin role
- `404` `not_found` — Job, result (or expired after TTL), or key not found for this organisation
- `413` `payload_too_large` — Upload exceeds `MAX_UPLOAD_SIZE_MB`
- `415` `unsupported_media_type` — File magic bytes do not match a supported image/PDF format
- `422` `validation_error` — Empty upload or invalid request payload
- `429` `rate_limit_exceeded` — Request or page quota exceeded (`Retry-After` header included; `retryable: true`)
- `500` `processing_error` — OCR worker error or timeout (`retryable: true`)
- `503` `service_unavailable` — Upstream dependency temporarily unavailable (`retryable: true`)
""".strip()

OPENAPI_TAGS = [
    {"name": "health", "description": "Liveness and dependency readiness probes."},
    {"name": "auth", "description": "Organisation registration, JWT login, and token refresh."},
    {
        "name": "jobs",
        "description": "Asynchronous OCR document submission, status polling, and result retrieval.",
    },
    {
        "name": "keys",
        "description": "Scoped API key creation, listing, zero-downtime rotation, and revocation.",
    },
    {
        "name": "organisations",
        "description": "Organisation profile, credit ledger history, and usage records.",
    },
    {
        "name": "dashboard",
        "description": "Aggregated telemetry and usage metrics for the developer portal.",
    },
    {"name": "dashboard-ui", "description": "Interactive HTML developer portal pages."},
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: purge stale orphaned temp files and warm OCR engine / Redis connection
    removed = cleanup_orphaned_temp_files()
    if removed:
        log.info("startup.temp_cleanup", removed=removed)
    log.info("startup.begin", env=settings.app_env)
    ocr = get_ocr_engine()
    ocr_ok = await ocr.health_check()
    log.info("startup.ocr_engine", ok=ocr_ok)

    store = get_job_store()
    store_ok = await store.health_check()
    log.info("startup.job_store", ok=store_ok)

    yield

    # Shutdown
    log.info("shutdown.begin")
    if hasattr(store, "close"):
        await store.close()  # type: ignore[union-attr]
    limiter = get_rate_limiter()
    if hasattr(limiter, "close"):
        await limiter.close()  # type: ignore[union-attr]
    log.info("shutdown.complete")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Obliq API",
        version="0.1.0",
        description=OPENAPI_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        contact={"name": "OBLIQ Engineering", "email": "security@obliq.in"},
        license_info={"name": "MIT", "identifier": "MIT"},
        default_response_class=ORJSONResponse,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
    )

    # OpenTelemetry — must happen after the app object exists
    configure_telemetry(app)

    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if settings.debug else [],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Exception handlers ────────────────────────────────────────────────

    @app.exception_handler(ObliqError)
    async def obliq_error_handler(request: Request, exc: ObliqError) -> ORJSONResponse:
        request_id = getattr(request.state, "request_id", None)
        log.warning(
            "request.error",
            code=exc.code,
            status=exc.status_code,
            request_id=request_id,
            path=request.url.path,
        )
        body = ErrorResponse(
            error=ErrorDetail(
                code=exc.code,
                message=exc.message,
                retryable=exc.retryable,
                details=exc.details,
                request_id=request_id,
            )
        )
        headers = {}
        if exc.code == "rate_limit_exceeded" and "retry_after" in exc.details:
            headers["Retry-After"] = str(exc.details["retry_after"])
        return ORJSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(),
            headers=headers,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> ORJSONResponse:
        request_id = getattr(request.state, "request_id", None)
        body = ErrorResponse(
            error=ErrorDetail(
                code="http_error",
                message=str(exc.detail),
                request_id=request_id,
            )
        )
        return ORJSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> ORJSONResponse:
        request_id = getattr(request.state, "request_id", None)
        sanitized_errors = [{k: v for k, v in err.items() if k != "input"} for err in exc.errors()]
        body = ErrorResponse(
            error=ErrorDetail(
                code="validation_error",
                message="Request validation failed",
                details={"errors": sanitized_errors},
                request_id=request_id,
            )
        )
        return ORJSONResponse(status_code=422, content=body.model_dump())

    # ── Static files ───────────────────────────────────────────────────────
    static_dir = Path(__file__).resolve().parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    # ── Routers ───────────────────────────────────────────────────────────
    app.include_router(health_router)
    app.include_router(ui_router)
    app.include_router(auth_router, prefix=settings.api_v1_prefix)
    app.include_router(jobs_router, prefix=settings.api_v1_prefix)
    app.include_router(keys_router, prefix=settings.api_v1_prefix)
    app.include_router(orgs_router, prefix=settings.api_v1_prefix)
    app.include_router(dashboard_router, prefix=settings.api_v1_prefix)

    return app


app = create_app()


# Required on Windows: multiprocessing 'spawn' re-imports this module in
# each worker process. Without this guard the entire app would initialise
# (including settings validation) inside every OCR worker process.
if __name__ == "__main__":
    import uvicorn

    uvicorn.run("obliq_api.main:app", host="0.0.0.0", port=8000, reload=True)
