"""Tiny SQL helpers. All values are bound parameters; SQL text is never built from input."""
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session


def _stmt(sql: str, params: dict):
    stmt = text(sql)
    lists = [bindparam(k, expanding=True) for k, v in params.items() if isinstance(v, (list, set, tuple))]
    return stmt.bindparams(*lists) if lists else stmt


def run(db: Session, sql: str, **params):
    return db.execute(_stmt(sql, params), {k: list(v) if isinstance(v, (set, tuple)) else v for k, v in params.items()})


def one(db: Session, sql: str, **params):
    row = run(db, sql, **params).mappings().first()
    return None if row is None else dict(row)


def rows(db: Session, sql: str, **params):
    return [dict(r) for r in run(db, sql, **params).mappings().all()]


def scalar(db: Session, sql: str, **params):
    return run(db, sql, **params).scalar()
