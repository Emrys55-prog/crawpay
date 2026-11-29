"""baseline: the schema imported from database/mpesa_app_schema.sql

Revision ID: 0001
Revises:
Create Date: 2026-11-29 12:00:00

This revision changes nothing. It marks the point where the hand-imported schema
(mpesa_app_schema.sql: 16 tables, 23 permissions, 1 role) becomes the starting state
for all future migrations.

Existing database (yours):   alembic stamp 0001
Brand-new empty database:    import database/mpesa_app_schema.sql, then alembic stamp 0001
Never run `alembic upgrade` on an unstamped database that already has these tables.
"""
from typing import Sequence, Union

revision: str = "0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    raise RuntimeError("Refusing to downgrade past the baseline: that would mean dropping the whole schema.")
