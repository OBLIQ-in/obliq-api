from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "organisation_name": "Acme Tax & Advisory LLP",
                "email": "admin@acme-tax.example",
                "password": "correct-horse-battery-staple",
                "full_name": "Riya Sharma",
            }
        }
    )

    organisation_name: str = Field(..., min_length=1, max_length=255)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str | None = Field(None, max_length=255)


class LoginRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "admin@acme-tax.example",
                "password": "correct-horse-battery-staple",
            }
        }
    )

    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "access_token": "<jwt_access_token>",
                "refresh_token": "<jwt_refresh_token>",
                "token_type": "bearer",
                "expires_in": 1800,
            }
        }
    )

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class RefreshRequest(BaseModel):
    refresh_token: str


class UserPublic(BaseModel):
    id: UUID
    email: str
    full_name: str | None
    role: str
    organisation_id: UUID
    email_verified: bool
