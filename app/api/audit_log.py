"""An organization's own audit trail, read only."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.security import Principal, require
from app.db.session import get_db
from app.services.auth.db import rows, scalar

router = APIRouter(prefix="/audit-log", tags=["audit log"])


@router.get("")
def entries(action: str | None = Query(None, max_length=100, pattern=r"^[a-z_.]+$"),
            page: int = Query(1, ge=1, le=100000), per_page: int = Query(25, ge=1, le=100),
            p: Principal = Depends(require("audit_logs.view")), db: Session = Depends(get_db)) -> dict:
    where, params = "a.organization_id = :o", {"o": p.organization_id}
    if action:  # "user" matches user.created, user.updated, ...
        where += " AND (a.action = :a OR a.action LIKE :l ESCAPE '!')"
        params.update(a=action, l=action.replace("_", "!_") + ".%")
    total = scalar(db, f"SELECT COUNT(*) FROM audit_logs a WHERE {where}", **params)
    # Someone outside the organization appears as the platform, with no name, email or address.
    found = rows(db,
        "SELECT a.id, a.action, a.resource_type, a.resource_id, a.details, a.created_at,"
        " IF(u.organization_id <=> a.organization_id, u.email, NULL) AS user_email,"
        " IF(u.id IS NOT NULL AND u.organization_id IS NULL, 1, 0) AS by_platform,"
        " IF(u.organization_id <=> a.organization_id, a.ip_address, NULL) AS ip_address"
        f" FROM audit_logs a LEFT JOIN users u ON u.id = a.user_id WHERE {where}"
        " ORDER BY a.id DESC LIMIT :n OFFSET :k", n=per_page, k=(page - 1) * per_page, **params)
    for row in found:
        row["by_platform"] = bool(row["by_platform"])
        row["created_at"] = row["created_at"].isoformat() + "Z"
        try:
            row["details"] = json.loads(row["details"]) if row["details"] else None
        except ValueError:
            row["details"] = None
    return {"success": True, "data": {"items": found, "total": total, "page": page, "per_page": per_page}}
