"""Pytest configuration and shared fixtures for ClassPulse backend tests."""

import os
import tempfile
from pathlib import Path

# Configure required env vars before importing app modules
_TEMP_PDF_DIR = tempfile.mkdtemp(prefix="classpulse_test_pdfs_")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/classpulse")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-key-for-classpulse-suite-2026")
os.environ.setdefault("PDF_STORAGE_DIR", _TEMP_PDF_DIR)
os.environ.setdefault("BCRYPT_ROUNDS", "12")

import pytest
from app.core.config import get_settings

get_settings.cache_clear()


@pytest.fixture(scope="session")
def temp_pdf_dir() -> Path:
    return Path(_TEMP_PDF_DIR)
