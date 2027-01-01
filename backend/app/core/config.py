"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings backed by environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    APP_NAME: str = "ClassPulse — Tuition Fee & Attendance Manager"
    API_V1_PREFIX: str = "/api/v1"
    ENVIRONMENT: str = "production"

    DATABASE_URL: str = Field(..., description="PostgreSQL connection string")
    JWT_SECRET_KEY: str = Field(..., min_length=16, description="HS256 signing secret")
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=480, ge=1)
    BCRYPT_ROUNDS: int = Field(default=12, ge=12, le=16)

    PDF_STORAGE_DIR: str = "./storage/receipts"
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    DEFAULT_INSTITUTE_NAME: str = "ClassPulse Tuition Institute"
    DEFAULT_INSTITUTE_ADDRESS: str = "Main Road, City"
    DEFAULT_INSTITUTE_PHONE: str = "+91-9876543210"
    DEFAULT_INSTITUTE_UPI_ID: str = "classpulse@upi"

    BOOTSTRAP_ADMIN_NAME: Optional[str] = None
    BOOTSTRAP_ADMIN_EMAIL: Optional[str] = None
    BOOTSTRAP_ADMIN_PASSWORD: Optional[str] = None

    SUPER_ADMIN_NAME: str = "Platform Super Admin"
    SUPER_ADMIN_EMAIL: Optional[str] = None
    SUPER_ADMIN_PASSWORD: Optional[str] = None

    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = Field(default=587, ge=1, le=65535)
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_FROM_EMAIL: Optional[str] = None
    SMTP_USE_TLS: bool = True

    MSG91_TEMPLATE_ABSENT_INFORM: Optional[str] = None
    MSG91_TEMPLATE_MARKS_SECURED: Optional[str] = None
    MSG91_TEMPLATE_FEE_RECEIPT: Optional[str] = None
    MSG91_TEMPLATE_LANG: str = "en"
    MSG91_AUTH_KEY: Optional[str] = None
    MSG91_INTEGRATED_NUMBER: Optional[str] = None
    MSG91_WEBHOOK_SECRET: Optional[str] = None

    WHATSAPP_AUTOMATION_ENABLED: bool = False
    WHATSAPP_PILOT_INSTITUTE_IDS: str = ""
    WHATSAPP_OPERATOR_RECEIPT_WINDOW_DAYS: int = Field(default=7, ge=0)

    @property
    def whatsapp_pilot_institute_ids_set(self) -> set[str]:
        return {
            item.strip().lower()
            for item in self.WHATSAPP_PILOT_INSTITUTE_IDS.split(",")
            if item.strip()
        }

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def validate_algorithm(cls, v: str) -> str:
        if v != "HS256":
            raise ValueError("JWT_ALGORITHM must be HS256 per contract")
        return v

    @field_validator("CORS_ORIGINS")
    @classmethod
    def validate_cors_origins(cls, v: str) -> str:
        origins = [origin.strip() for origin in v.split(",") if origin.strip()]
        if "*" in origins:
            raise ValueError("Wildcard '*' is not allowed in CORS_ORIGINS when allow_credentials=True.")
        return v

    @property
    def async_database_url(self) -> str:
        url = self.DATABASE_URL
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        elif url.startswith("postgresql+psycopg://"):
            url = url.replace("postgresql+psycopg://", "postgresql+asyncpg://", 1)
        if "sslmode=require" in url:
            url = url.replace("sslmode=require", "ssl=require")
        return url

    @property
    def sync_database_url(self) -> str:
        url = self.DATABASE_URL
        if url.startswith("postgresql+asyncpg://"):
            return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def pdf_storage_path(self) -> Path:
        return Path(self.PDF_STORAGE_DIR).resolve()


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
