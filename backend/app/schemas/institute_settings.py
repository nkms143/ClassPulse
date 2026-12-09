"""Institute settings schemas (API-006, API-007)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import INSTITUTE_PHONE_REGEX, NON_WHITESPACE_REGEX, UPI_ID_REGEX


class InstituteSettingsGetResponse(BaseModel):
    """GET /api/v1/settings/institute response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    institute_name: str
    address: str
    phone: str
    upi_id: str
    updated_at: datetime


class InstituteSettingsUpdateRequest(BaseModel):
    """PUT /api/v1/settings/institute payload."""

    institute_name: str = Field(min_length=2, max_length=150, pattern=NON_WHITESPACE_REGEX)
    address: str = Field(min_length=2, max_length=500, pattern=NON_WHITESPACE_REGEX)
    phone: str = Field(min_length=7, max_length=20, pattern=INSTITUTE_PHONE_REGEX)
    upi_id: str = Field(min_length=3, max_length=120, pattern=UPI_ID_REGEX)


class InstituteSettingsUpdateResponse(BaseModel):
    """PUT /api/v1/settings/institute response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    institute_name: str
    address: str
    phone: str
    upi_id: str
    updated_by: UUID | None
    updated_at: datetime
