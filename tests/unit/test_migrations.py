"""Checks the migration scripts WITHOUT a database."""
import importlib.util

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.config import PROJECT_ROOT, get_settings


@pytest.fixture
def cfg():
    return Config(str(PROJECT_ROOT / "alembic.ini"))


def test_there_is_exactly_one_head(cfg):
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["0006"]
    assert script.get_revision("0001").down_revision is None


def test_the_baseline_changes_nothing_and_cannot_be_downgraded(cfg):
    script = ScriptDirectory.from_config(cfg)
    spec = importlib.util.spec_from_file_location("baseline", script.get_revision("0001").path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.upgrade()
    with pytest.raises(RuntimeError):
        module.downgrade()


def test_offline_sql_generation_works_without_a_connection(cfg, monkeypatch, capsys):
    monkeypatch.setenv("DB_DATABASE", "offline_db")
    monkeypatch.setenv("DB_USERNAME", "offline_user")
    monkeypatch.setenv("PAYMENT_ENVIRONMENT", "sandbox")
    get_settings.cache_clear()
    try:
        command.upgrade(cfg, "0001", sql=True)
    finally:
        get_settings.cache_clear()
    sql = capsys.readouterr().out
    assert "CREATE TABLE alembic_version" in sql and "'0001'" in sql
