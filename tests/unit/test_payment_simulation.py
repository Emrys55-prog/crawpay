from hashlib import sha256
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.api import transactions
from app.api.schemas import SimulationIn
from app.core.errors import AppError
from app.services.payments import simulation


@pytest.mark.parametrize("production,environment", [(True, "sandbox"), (False, "production")])
def test_simulation_refuses_non_development_sandbox(monkeypatch, production, environment):
    monkeypatch.setattr(transactions, "settings_of", lambda _: SimpleNamespace(
        is_production=production, payment_environment=environment))
    with pytest.raises(AppError) as error:
        transactions.simulate_payment(SimulationIn(client_id=1, amount=10), None, "key", None, None)
    assert error.value.status_code == 404


@pytest.mark.parametrize("amount", [0, -1, 250001, "10", True])
def test_simulation_amount_is_a_bounded_integer(amount):
    with pytest.raises(ValidationError):
        SimulationIn(client_id=1, amount=amount)


def test_simulation_retries_return_existing_payment(monkeypatch):
    calls = []

    def lookup(db, sql, **params):
        calls.append(params)
        if "FROM clients" in sql:
            return {"id": 5, "status": "active", "environment": "sandbox"}
        return {"id": 42, "request_hash": sha256(b"10").hexdigest()}

    monkeypatch.setattr(simulation, "one", lookup)
    assert simulation.successful(None, 7, 5, 10, "key") == (42, False)
    assert calls[0] == {"c": 5, "o": 7}
    with pytest.raises(AppError) as error:
        simulation.successful(None, 7, 5, 20, "key")
    assert error.value.code == "IDEMPOTENCY_CONFLICT"


def test_simulation_rejects_inaccessible_client(monkeypatch):
    monkeypatch.setattr(simulation, "one", lambda *args, **kwargs: None)
    with pytest.raises(AppError) as error:
        simulation.successful(None, 7, 5, 10, "key")
    assert error.value.status_code == 404
