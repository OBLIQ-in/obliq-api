from uuid import UUID

from fastapi import APIRouter, Depends, File, Header, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from obliq_api.db.session import get_db
from obliq_api.dependencies import (
    AuthContext,
    check_rate_limits,
    get_job_store,
    get_ocr_engine,
    get_rate_limiter,
    get_request_id,
    require_scope,
)
from obliq_api.protocols import JobStore, OCREngine, RateLimiter
from obliq_api.schemas.common import (
    ErrorResponse,
    JobCreatedResponse,
    JobStatusResponse,
    OCRResult,
)
from obliq_api.services.jobs import JobService

router = APIRouter(prefix="/jobs", tags=["jobs"])

_ERROR_RESPONSES_SUBMIT: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorResponse, "description": "Missing, expired, or invalid API key"},
    402: {"model": ErrorResponse, "description": "Insufficient organisation credits"},
    403: {"model": ErrorResponse, "description": "API key lacks `ocr:write` scope"},
    413: {"model": ErrorResponse, "description": "File exceeds `MAX_UPLOAD_SIZE_MB` (50 MB)"},
    415: {"model": ErrorResponse, "description": "Unsupported or unrecognized file magic bytes"},
    422: {"model": ErrorResponse, "description": "Empty upload or invalid multipart request"},
    429: {
        "model": ErrorResponse,
        "description": "Rate limit exceeded (check `Retry-After` header)",
    },
}

_ERROR_RESPONSES_READ: dict[int | str, dict[str, object]] = {
    400: {
        "model": ErrorResponse,
        "description": "Job is not yet in a terminal completed state (`job_not_ready`)",
    },
    401: {"model": ErrorResponse, "description": "Missing, expired, or invalid API key"},
    403: {"model": ErrorResponse, "description": "API key lacks `ocr:read` scope"},
    404: {"model": ErrorResponse, "description": "Job or result not found or expired past TTL"},
}


@router.post(
    "",
    status_code=202,
    response_model=JobCreatedResponse,
    summary="Submit an OCR job",
    responses=_ERROR_RESPONSES_SUBMIT,
)
async def submit_job(
    request: Request,
    file: UploadFile = File(
        ...,
        description="PDF or image file (PDF, JPEG, PNG, TIFF, GIF, BMP, WebP; max 50 MB / 200 pages).",
    ),
    idempotency_key: str | None = Header(
        None,
        alias="Idempotency-Key",
        description="Optional client-supplied idempotency key to prevent duplicate credit reservations.",
    ),
    ctx: AuthContext = Depends(require_scope("ocr:write")),
    db: AsyncSession = Depends(get_db),
    job_store: JobStore = Depends(get_job_store),
    ocr: OCREngine = Depends(get_ocr_engine),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> JobCreatedResponse:
    """Validate uploaded document, reserve estimated credits, and queue asynchronous OCR processing."""
    request_id = await get_request_id(request)
    await check_rate_limits(request, ctx, limiter)
    service = JobService(db, job_store, ocr)
    job = await service.submit(
        file,
        organisation_id=ctx.organisation_id,
        api_key_id=ctx.api_key.id if ctx.api_key else None,
        is_internal=ctx.is_internal,
        request_id=request_id,
        idempotency_key=idempotency_key,
    )
    return JobCreatedResponse(id=UUID(str(job["id"])), status=str(job["status"]))


@router.get(
    "/{job_id}",
    response_model=JobStatusResponse,
    summary="Poll OCR job status",
    responses={k: v for k, v in _ERROR_RESPONSES_READ.items() if k in (401, 403, 404)},
)
async def get_job_status(
    job_id: UUID,
    ctx: AuthContext = Depends(require_scope("ocr:read")),
    db: AsyncSession = Depends(get_db),
    job_store: JobStore = Depends(get_job_store),
    ocr: OCREngine = Depends(get_ocr_engine),
) -> JobStatusResponse:
    """Retrieve current status (`queued`, `processing`, `succeeded`, `partial`, or `failed`) for an OCR job."""
    service = JobService(db, job_store, ocr)
    job = await service.get_status(job_id, ctx.organisation_id)
    return JobStatusResponse(
        id=job_id,
        status=job["status"],
        page_count=job.get("page_count") or job.get("estimated_pages"),
        created_at=job.get("created_at"),
        updated_at=job.get("updated_at"),
        error_code=job.get("error_code"),
        error_message=job.get("error_message"),
    )


@router.get(
    "/{job_id}/result",
    response_model=OCRResult,
    summary="Fetch extracted OCR result",
    responses=_ERROR_RESPONSES_READ,
)
async def get_job_result(
    job_id: UUID,
    ctx: AuthContext = Depends(require_scope("ocr:read")),
    db: AsyncSession = Depends(get_db),
    job_store: JobStore = Depends(get_job_store),
    ocr: OCREngine = Depends(get_ocr_engine),
) -> OCRResult:
    """Fetch page-by-page extracted text and confidence scores once a job is `succeeded` or `partial`."""
    service = JobService(db, job_store, ocr)
    result = await service.get_result(job_id, ctx.organisation_id)
    return OCRResult(
        job_id=job_id,
        page_count=result["page_count"],
        pages=result["pages"],
        status=result["status"],
        processing_time_ms=result.get("processing_time_ms"),
        device=result.get("device"),
    )
