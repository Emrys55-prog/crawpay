"""Shared FastAPI dependencies."""
from __future__ import annotations

from functools import lru_cache

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.config import environment_mapping
from app.db.session import get_db
from app.services.mpesa.credentials import OrganizationCredentialService
from app.services.security.encryption import EncryptionService


@lru_cache
def get_encryption_service() -> EncryptionService:
    return EncryptionService.from_environment(environment_mapping())


def get_credential_service(
    db: Session = Depends(get_db),
    encryption: EncryptionService = Depends(get_encryption_service),
) -> OrganizationCredentialService:
    return OrganizationCredentialService(db, encryption)
