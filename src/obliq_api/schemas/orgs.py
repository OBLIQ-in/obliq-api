from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class OrganisationPublic(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "id": "c7a8d9e0-1234-4abc-9def-0123456789ab",
                "name": "Acme Tax & Advisory LLP",
                "slug": "acme-tax-advisory",
                "credit_balance": 9942,
                "starting_grant": 10000,
                "status": "active",
                "created_at": "2026-11-15T09:00:00Z",
            }
        },
    )

    id: UUID
    name: str
    slug: str | None
    credit_balance: int
    starting_grant: int
    status: str
    created_at: datetime


class CreditLedgerEntry(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "id": "d1e2f3a4-5678-4bcd-8efa-1234567890cd",
                "entry_type": "reserve",
                "amount": -2,
                "balance_after": 9998,
                "reference_type": "job",
                "reference_id": "b55433be-948b-4929-91e7-a04b93d859d7",
                "created_at": "2026-11-17T12:00:00Z",
            }
        },
    )

    id: UUID
    entry_type: str
    amount: int
    balance_after: int
    reference_type: str | None
    reference_id: str | None
    created_at: datetime


class UsageRecordPublic(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "id": "f9e8d7c6-5432-4fed-cba9-876543210fed",
                "request_id": "7f3c9f10-4b2a-4d2e-9a1b-8c4f1d2e3a4b",
                "job_id": "b55433be-948b-4929-91e7-a04b93d859d7",
                "endpoint": "/v1/jobs",
                "status": "succeeded",
                "http_status": 200,
                "pages_processed": 2,
                "credits_charged": 2,
                "duration_ms": 420,
                "error_code": None,
                "created_at": "2026-11-17T12:00:02Z",
            }
        },
    )

    id: UUID
    request_id: str
    job_id: UUID | None
    endpoint: str
    status: str
    http_status: int | None
    pages_processed: int
    credits_charged: int
    duration_ms: int | None
    error_code: str | None
    created_at: datetime
