"""Phase 3 fixtures: a real app against the DEVELOPMENT database, with throw-away organizations and users."""
import secrets
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import get_settings
from app.factory import create_app
from app.services.auth import passwords, rbac
from app.services.auth.db import run

PW = "correct-horse-battery-staple-1"
FAST = dict(allowed_hosts="testserver", argon2_memory_kib=19456, argon2_time_cost=2, argon2_parallelism=1,
            csrf_key=SecretStr("test-only-csrf-key-0123456789abcdef-xyz"), app_url="http://testserver", payment_environment="sandbox",
            webhook_allow_loopback=False)


class Client:
    """A TestClient that remembers the CSRF token returned by login."""

    def __init__(self, app):
        self.http = TestClient(app, headers={"Sec-Fetch-Site": "same-origin"})
        self.csrf = None
        self.app = app

    def _follow_deployment(self):
        """deployment() swaps environments under one login; a real browser has one site per cookie."""
        jar, name = self.http.cookies, self.app.state.settings.session_cookie_name
        for other, value in [(c.name, c.value) for c in jar.jar]:
            if other != name and other.endswith("_session") and name not in jar:
                jar.set(name, value)

    def login(self, email, password=PW):
        r = self.http.post("/api/v1/auth/login", json={"email": email, "password": password})
        if r.status_code == 200:
            self.csrf = r.json()["data"]["csrf_token"]
        return r

    def call(self, method, path, json=None, csrf=True, **kw):
        self._follow_deployment()
        headers = {"X-CSRF-Token": self.csrf} if csrf and self.csrf else {}
        return self.http.request(method, "/api/v1" + path, json=json, headers=headers, **kw)

    get = lambda self, p, **k: self.call("GET", p, **k)
    post = lambda self, p, json=None, **k: self.call("POST", p, json, **k)
    patch = lambda self, p, json=None, **k: self.call("PATCH", p, json, **k)
    put = lambda self, p, json=None, **k: self.call("PUT", p, json, **k)
    delete = lambda self, p, **k: self.call("DELETE", p, **k)


def _world(engine, settings):
    conn = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    tag = secrets.token_hex(4)
    w = SimpleNamespace(conn=conn, tag=tag, orgs=[], users=[], settings=settings)
    service = passwords.password_service(settings)
    pw_hash = service.hash(PW)

    class _Db:  # run() needs a Session-like object; the autocommit connection works the same way
        execute = staticmethod(conn.execute)

    def mkorg():
        org = conn.execute(text("INSERT INTO organizations (name, contact_email) VALUES (:n, :e)"),
                           {"n": f"__t_{tag}_{len(w.orgs)}", "e": f"o{len(w.orgs)}-{tag}@example.invalid"}).lastrowid
        w.orgs.append(org)
        return org, rbac.create_client_admin_role(_Db, org)

    def mkrole(org, name, perms):
        rid = conn.execute(text("INSERT INTO roles (organization_id, name) VALUES (:o, :n)"), {"o": org, "n": name}).lastrowid
        conn.execute(text("INSERT INTO role_permissions (role_id, permission_id) SELECT :r, id FROM permissions WHERE name IN :p")
                     .bindparams(__import__("sqlalchemy").bindparam("p", expanding=True)), {"r": rid, "p": list(perms)})
        return rid

    def mkuser(org, roles=(), password=PW, status="active", name="Test User"):
        email = f"u{len(w.users)}-{tag}@example.invalid"
        uid = conn.execute(text("INSERT INTO users (organization_id, name, email, password_hash, status)"
                                " VALUES (:o, :n, :e, :h, :s)"),
                           {"o": org, "n": name, "e": email, "h": pw_hash if password else None, "s": status}).lastrowid
        for r in roles:
            conn.execute(text("INSERT INTO user_roles (user_id, role_id, scope_key) VALUES (:u, :r, :o)"),
                         {"u": uid, "r": r, "o": org or 0})
        w.users.append(uid)
        return SimpleNamespace(id=uid, email=email, org=org)

    def sql(query, **p):
        return conn.execute(text(query), p)

    w.mkorg, w.mkrole, w.mkuser, w.sql = mkorg, mkrole, mkuser, sql
    return w


@pytest.fixture(scope="module")
def world(engine):
    settings = get_settings().model_copy(update={**FAST, "mfa_required": False})
    w = _world(engine, settings)
    yield w
    c = w.conn
    users = ",".join(str(i) for i in w.users) or "0"
    orgs = ",".join(str(i) for i in w.orgs) or "0"
    for q in (f"DELETE FROM clients WHERE organization_id IN ({orgs})",
              f"DELETE FROM deletion_requests WHERE organization_id IN ({orgs})",
              f"DELETE FROM recovery_requests WHERE organization_id IN ({orgs})",
              f"DELETE FROM organization_credentials WHERE organization_id IN ({orgs})",
              f"DELETE FROM audit_logs WHERE user_id IN ({users}) OR organization_id IN ({orgs})",
              f"DELETE FROM login_attempts WHERE email LIKE '%-{w.tag}@example.%' OR ip_address = 'testclient'"
              f" OR email REGEXP '^(pw|mfa):({users.replace(',', '|')})$'",
              f"DELETE FROM users WHERE id IN ({users})",
              f"DELETE FROM roles WHERE organization_id IN ({orgs})",
              f"DELETE FROM organizations WHERE id IN ({orgs})"):
        c.execute(text(q))
    c.close()


@pytest.fixture(scope="module")
def app(world):
    return create_app(world.settings, setup_logging=False)


@pytest.fixture
def mfa_app(world):
    return create_app(world.settings.model_copy(update={"mfa_required": True}), setup_logging=False)


@pytest.fixture(autouse=True)
def _fresh_throttle(world):
    world.sql("DELETE FROM login_attempts WHERE ip_address = 'testclient'")


@pytest.fixture
def org(world):
    """An organization with a Client Admin, a Manager (not everything), a Viewer and a second organization's admin."""
    o, admin_role = world.mkorg()
    manager_role = world.mkrole(o, "Manager", ["users.view", "users.create", "users.update", "users.disable",
                                               "roles.view", "roles.create", "roles.update", "roles.delete", "roles.assign"])
    viewer_role = world.mkrole(o, "Viewer", ["users.view", "roles.view"])
    return SimpleNamespace(id=o, admin_role=admin_role, manager_role=manager_role, viewer_role=viewer_role,
                           admin=world.mkuser(o, [admin_role]), manager=world.mkuser(o, [manager_role]),
                           viewer=world.mkuser(o, [viewer_role]))


@contextmanager
def deployment(app, environment):
    """Runs the app as the sandbox or the live deployment for the length of the block."""
    before = app.state.settings
    app.state.settings = before.model_copy(update={"payment_environment": environment})
    try:
        yield
    finally:
        app.state.settings = before


def login(app, user, password=PW) -> Client:
    c = Client(app)
    assert c.login(user.email, password).status_code == 200
    return c
