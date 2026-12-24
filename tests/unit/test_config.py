import pytest
from pydantic import ValidationError

from app.core.config import PROJECT_ROOT


def test_defaults_and_derived_values(make_settings):
    s = make_settings()
    assert s.allowed_hosts_list == ["testserver"]
    assert not s.is_production
    assert s.database_url.drivername == "mysql+pymysql"
    assert s.database_url.database == "test_db"


def test_log_level_is_case_insensitive_and_validated(make_settings):
    assert make_settings(log_level="debug").log_level == "DEBUG"
    with pytest.raises(ValidationError):
        make_settings(log_level="loud")


def test_allowed_hosts_are_trimmed_and_required(make_settings):
    assert make_settings(allowed_hosts=" a.example , b.example ").allowed_hosts_list == ["a.example", "b.example"]
    with pytest.raises(ValidationError):
        make_settings(allowed_hosts=" , ")


def test_database_url_escapes_special_characters_in_the_password(make_settings):
    s = make_settings(db_password="p@ss/w:rd#1")
    rendered = s.database_url.render_as_string(hide_password=False)
    assert rendered.count("@") == 1               # only the real separator
    assert s.database_url.password == "p@ss/w:rd#1"  # round-trips unchanged
    assert "p@ss" not in repr(s)                  # SecretStr hides it in repr


def test_migration_account_is_used_only_when_configured(make_settings):
    assert make_settings().migration_database_url.username == "test_user"
    s = make_settings(db_migration_username="mig_user", db_migration_password="mig-pass")
    assert s.migration_database_url.username == "mig_user"
    assert s.migration_database_url.password == "mig-pass"
    assert s.database_url.username == "test_user"


def test_relative_log_path_resolves_against_the_project_root(make_settings):
    from pathlib import Path

    assert make_settings(log_path=Path("storage/logs")).log_dir == PROJECT_ROOT / "storage" / "logs"


GOOD_PROD = dict(app_env="production", app_url="https://pay.example.com", allowed_hosts="pay.example.com", db_password="x",
                 smtp_host="smtp.example.com", smtp_from="no-reply@example.com", support_email="help@example.com")


def test_production_accepts_a_safe_configuration(make_settings):
    assert make_settings(**GOOD_PROD).is_production


@pytest.mark.parametrize(
    "bad",
    [
        dict(app_debug=True),
        dict(app_url="http://pay.example.com"),
        dict(allowed_hosts="*"),
        dict(allowed_hosts="localhost,127.0.0.1"),
        dict(db_password=""),
        dict(smtp_host=""),
        dict(smtp_security="none"),
    ],
)
def test_production_refuses_unsafe_configuration(make_settings, bad):
    with pytest.raises(ValidationError):
        make_settings(**{**GOOD_PROD, **bad})
