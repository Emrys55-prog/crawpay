from datetime import date

import pytest

from app.core.errors import AppError
from app.services.payments import reports


def test_takings_includes_finished_counts_and_empty_periods(monkeypatch):
    calls = []

    def fetch(db, sql, **params):
        calls.append(params)
        return [{"period": "2026-12-02", "attempts": 4, "successful": 2, "finished": 3, "total": 150}]

    monkeypatch.setattr(reports, "rows", fetch)
    result = reports.takings(None, 17, date(2026, 12, 1), date(2026, 12, 3), "day")
    assert calls[0]["o"] == 17
    assert result[0] == {"period": "2026-12-01", "attempts": 0, "successful": 0, "finished": 0,
                         "total": 0, "success_rate": None}
    assert result[1]["finished"] == 3 and result[1]["success_rate"] == 66.7
    assert result[2]["period"] == "2026-12-03"
    assert reports.takings_csv(result).splitlines()[0] == "period,attempts,successful,total,success_rate"


def test_takings_months_and_range_limits(monkeypatch):
    monkeypatch.setattr(reports, "rows", lambda *args, **kwargs: [])
    result = reports.takings(None, 17, date(2026, 11, 29), date(2027, 1, 2), "month")
    assert [row["period"] for row in result] == ["2026-11", "2026-12", "2027-01"]
    assert reports.date_range(date(2026, 1, 1), date(2026, 1, 1)) == (date(2026, 1, 1), date(2026, 1, 1))
    with pytest.raises(AppError):
        reports.date_range(date(2025, 1, 1), date(2026, 1, 2))
