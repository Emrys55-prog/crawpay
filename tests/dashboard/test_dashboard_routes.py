"""Routes for the fuller dashboard: reports, checklist, sessions and platform pages."""
from tests.auth.conftest import _fresh_throttle, app, login, org, world  # noqa: F401
from tests.dashboard.test_dashboard import data, idle, shop  # noqa: F401
from tests.organizations.conftest import outbox, root  # noqa: F401

from app.services import health

ORGANIZATION = ["/reports/overview", "/reports/takings", "/reports/clients", "/reports/failures",
                "/transactions/attention", "/organization/setup"]


def test_reports_add_up_and_stay_in_their_organization(app, shop, world):
    admin, _ = shop
    today = data(admin.get("/reports/overview"))["today"]
    assert today["total"] == 100 and today["success_rate"] == 50.0 and today["previous"]["total"] == 0
    days = data(admin.get("/reports/takings"))
    assert len(days) == 30 and days[-1]["total"] == 100
    assert days[-1]["finished"] == 2 and days[-1]["successful"] == 1
    assert days[-1]["success_rate"] == 50.0
    assert sum(m["total"] for m in data(admin.get("/reports/takings?group=month"))) == 100
    assert data(admin.get("/reports/clients"))[0]["total"] == 100
    assert data(admin.get("/reports/failures"))[0]["count"] == 1
    assert "period,attempts" in admin.get("/reports/takings/export").text
    assert admin.get("/reports/takings?date_from=2020-01-01").status_code == 422
    other, role = world.mkorg()
    stranger = login(app, world.mkuser(other, [role]))
    assert data(stranger.get("/reports/overview"))["today"]["total"] == 0
    assert data(stranger.get("/reports/clients")) == []


def test_super_admin_gets_no_organization_reports(shop, root):
    for path in ORGANIZATION:
        assert root.get(path).status_code == 403, path


def test_checklist_receipt_and_attention(shop, org, world):
    admin, _ = shop
    setup = data(admin.get("/organization/setup"))
    assert setup["steps"]["client"] and setup["steps"]["first_payment"] and not setup["complete"]
    paid = data(admin.get("/transactions?status=SUCCESS"))["items"][0]["id"]
    unpaid = data(admin.get("/transactions?status=FAILED"))["items"][0]["id"]
    assert data(admin.get(f"/transactions/{paid}/receipt"))["amount"] == 100
    assert admin.get(f"/transactions/{unpaid}/receipt").status_code == 409
    assert isinstance(data(admin.get(f"/transactions/{paid}/deliveries")), list)
    assert data(admin.get("/transactions/attention"))["payments"] == []
    world.sql("UPDATE transactions SET status = 'PENDING', created_at = NOW() - INTERVAL 1 HOUR WHERE id = :i", i=unpaid)
    assert [p["id"] for p in data(admin.get("/transactions/attention"))["payments"]] == [unpaid]


def test_attention_separates_unknown_and_overdue_and_hides_webhooks_without_permission(shop, org, world, app):
    admin, _ = shop
    ids = [p["id"] for p in data(admin.get("/transactions"))["items"]]
    world.sql("UPDATE transactions SET status = 'PENDING', created_at = NOW() - INTERVAL 1 HOUR"
              " WHERE organization_id = :o", o=org.id)
    world.sql("UPDATE stk_requests s JOIN transactions t ON t.stk_request_id = s.id"
              " SET s.status = 'UNKNOWN' WHERE t.organization_id = :o AND t.id = :i", o=org.id, i=ids[0])
    result = data(admin.get("/transactions/attention"))
    assert result["counts"] == {"unknown": 1, "overdue": 1}
    assert {p["id"]: p["attention_reason"] for p in result["payments"]}[ids[0]] == "unknown"
    assert result["failed_webhooks"] == 0 and result["webhook_deliveries"] == []
    role = world.mkrole(org.id, "Payments only " + world.tag, ["transactions.view"])
    viewer = login(app, world.mkuser(org.id, [role]))
    restricted = data(viewer.get("/transactions/attention"))
    assert restricted["counts"] == result["counts"]
    assert restricted["failed_webhooks"] is None and restricted["webhook_deliveries"] == []


def test_a_user_sees_and_ends_only_their_own_sessions(app, org):
    first, second = login(app, org.admin), login(app, org.admin)
    listed = data(first.get("/auth/sessions"))["items"]
    assert len(listed) >= 2 and sum(s["current"] for s in listed) == 1
    other = login(app, org.viewer)
    mine = next(s["id"] for s in listed if s["current"])
    assert other.call("DELETE", f"/auth/sessions/{mine}").status_code == 404
    assert data(first.post("/auth/sessions/revoke-others"))["revoked"] >= 1
    assert second.get("/auth/me").status_code == 401 and first.get("/auth/me").status_code == 200


def test_platform_pages(app, root, org, world):
    assert set(data(root.get("/platform/growth"))) == {"new_per_month", "oldest_waiting"}
    log = data(root.get("/platform/audit-log"))
    assert all(item["user_email"] != org.admin.email for item in log["items"])
    with_worker = data(root.get("/platform/health"))
    assert with_worker["database"] and {w["name"] for w in with_worker["workers"]} == set(health.WORKERS)
    admin = login(app, org.admin)
    for path in ("/platform/growth", "/platform/audit-log", "/platform/health"):
        assert admin.get(path).status_code == 403, path
