from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ApiKeyCreate(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "nextjs-prod-backend",
                "scopes": ["ocr:read", "ocr:write"],
                "expires_in_days": 90,
            }
        }
    )

    name: str = Field(..., min_length=1, max_length=128)
    scopes: list[str] = Field(default_factory=lambda: ["ocr:read", "ocr:write"])
    expires_in_days: int | None = Field(default=None, ge=1, le=365)


class ApiKeyCreated(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
                "name": "nextjs-prod-backend",
                "key_prefix": "obliq_live_example",
                "key": "<your_obliq_api_key>",
                "scopes": ["ocr:read", "ocr:write"],
                "expires_at": "2027-02-15T00:00:00Z",
                "is_internal": False,
                "created_at": "2026-11-17T00:00:00Z",
            }
        }
    )

    id: UUID
    name: str
    key_prefix: str
    key: str  # full key shown only once
    scopes: list[str] = Field(default_factory=lambda: ["ocr:read", "ocr:write"])
    expires_at: datetime | None = None
    is_internal: bool
    created_at: datetime


class ApiKeyRotate(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {"grace_period_hours": 24}})

    grace_period_hours: int = Field(default=24, ge=0, le=168)


class ApiKeyPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    key_prefix: str
    scopes: list[str] = Field(default_factory=lambda: ["ocr:read", "ocr:write"])
    expires_at: datetime | None = None
    is_internal: bool
    status: str
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class ApiKeyList(BaseModel):
    keys: list[ApiKeyPublic]
