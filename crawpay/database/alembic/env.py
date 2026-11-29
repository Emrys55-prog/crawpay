"""Alembic environment: connection settings come from the app's own settings (.env)."""
import logging

from alembic import context
from sqlalchemy import create_engine, pool

from app.core.config import get_settings

if not logging.getLogger().handlers:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")

# No ORM models yet, so autogenerate is unavailable: write migrations by hand with op.execute()/op.*.
target_metadata = None


def run_migrations_offline() -> None:
    """Emit SQL to stdout without connecting:  alembic upgrade 0001 --sql"""
    url = get_settings().migration_database_url.render_as_string(hide_password=False)
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # Uses DB_MIGRATION_USERNAME/PASSWORD when set, otherwise the runtime account.
    engine = create_engine(get_settings().migration_database_url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
