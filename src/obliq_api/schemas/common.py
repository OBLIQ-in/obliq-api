from datetime import datetime
from typing import Any, Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class ErrorDetail(BaseModel):
    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None


class ErrorResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "error": {
                    "code": "insufficient_credits",
                    "message": "Not enough credits to process this request",
                    "retryable": False,
                    "details": {"remaining_credits": 0},
                    "request_id": "7f3c9f10-4b2a-4d2e-9a1b-8c4f1d2e3a4b",
                }
            }
        }
    )

    error: ErrorDetail


class HealthResponse(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {"status": "ok", "version": "0.1.0"}})

    status: str
    version: str = "0.1.0"


class ReadyResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "checks": {"database": True, "job_store": True, "ocr_engine": True},
            }
        }
    )

    status: str
    checks: dict[str, bool]


class JobCreatedResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "b55433be-948b-4929-91e7-a04b93d859d7",
                "status": "queued",
            }
        }
    )

    id: UUID
    status: str


class PageResult(BaseModel):
    page_number: int
    text: str | None = None
    confidence: float | None = None
    # "ok" | "blank" | "low_confidence" | "failed"
    status: str = "ok"
    # Fields populated by obliq-ocr; None when using the stub
    method: str | None = None  # "text_layer" | "ocr" | "blank"
    reason: str | None = None  # human-readable routing reason
    n_chars: int | None = None  # character count on the page
    seconds: float | None = None  # per-page processing time
    bounding_boxes: list[dict[str, Any]] | None = None
    error: str | None = None


class OCRResult(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "job_id": "b55433be-948b-4929-91e7-a04b93d859d7",
                "page_count": 1,
                "status": "succeeded",
                "processing_time_ms": 182,
                "device": "cpu",
                "pages": [
                    {
                        "page_number": 1,
                        "text": "TAX INVOICE #INV-2026-0042 ...",
                        "confidence": 0.98,
                        "status": "ok",
                        "method": "text_layer",
                        "reason": "native digital text",
                        "n_chars": 412,
                        "seconds": 0.14,
                        "bounding_boxes": None,
                        "error": None,
                    }
                ],
            }
        }
    )

    job_id: UUID | None = None
    page_count: int
    pages: list[PageResult]
    status: str  # succeeded | partial | failed
    processing_time_ms: int | None = None
    device: str | None = None  # "CPU" | "CUDA" | "stub" etc.


class JobStatusResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "b55433be-948b-4929-91e7-a04b93d859d7",
                "status": "succeeded",
                "page_count": 2,
                "created_at": "2026-11-17T12:00:00Z",
                "updated_at": "2026-11-17T12:00:02Z",
                "error_code": None,
                "error_message": None,
            }
        }
    )

    id: UUID
    status: str  # queued | processing | succeeded | failed | expired
    page_count: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    error_code: str | None = None
    error_message: str | None = None


class CreditsInfo(BaseModel):
    remaining: int
    charged: int | None = None


class MessageResponse(BaseModel):
    message: str


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int
    has_more: bool
