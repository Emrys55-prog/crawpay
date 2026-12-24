import re

import pytest

from tests.auth.conftest import _fresh_throttle, app, login, mfa_app, org, world  # noqa: F401


class Outbox:
    def __init__(self):
        self.mails, self.working = [], True

    def send(self, mail):
        if self.working:
            self.mails.append(mail)
        return self.working

    def send_all(self, mails):
        for mail in mails:
            self.send(mail)

    def to(self, email):
        return [m for m in self.mails if m.to == email]

    def token(self, email, kind):
        return re.findall(rf"/link#{kind}=([\w-]+)", "\n".join(m.body for m in self.to(email)))[-1]


@pytest.fixture
def outbox(app):
    original, app.state.mailer = app.state.mailer, Outbox()
    yield app.state.mailer
    app.state.mailer = original


@pytest.fixture
def root(app, world):
    role = world.sql("SELECT id FROM roles WHERE organization_id IS NULL AND name = 'Super Admin'").scalar()
    user = world.mkuser(None, [role])
    client = login(app, user)
    client.user = user
    return client
