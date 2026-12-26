from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.app.api import quotation_scheduler


TEST_TOKEN = "test-only-scheduler-token"


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(quotation_scheduler.router)
    with TestClient(app) as test_client:
        yield test_client


def configure_secret(monkeypatch, secret=TEST_TOKEN):
    value = SecretStr(secret) if secret is not None else None
    monkeypatch.setattr(
        quotation_scheduler,
        "get_settings",
        lambda: SimpleNamespace(quotation_scheduler_secret=value),
    )


def test_missing_scheduler_token_returns_401(client, monkeypatch):
    configure_secret(monkeypatch)

    response = client.post(
        "/api/v1/internal/quotation-followups/run"
    )

    assert response.status_code == 401


def test_invalid_scheduler_token_returns_401(client, monkeypatch):
    configure_secret(monkeypatch)

    response = client.post(
        "/api/v1/internal/quotation-followups/run",
        headers={"X-WorkPilot-Scheduler-Token": "wrong-test-token"},
    )

    assert response.status_code == 401


def test_unconfigured_scheduler_secret_returns_503(client, monkeypatch):
    configure_secret(monkeypatch, None)

    response = client.post(
        "/api/v1/internal/quotation-followups/run",
        headers={"X-WorkPilot-Scheduler-Token": TEST_TOKEN},
    )

    assert response.status_code == 503

def test_empty_scheduler_secret_returns_503(client, monkeypatch):
    configure_secret(monkeypatch, "")

    response = client.post(
        "/api/v1/internal/quotation-followups/run",
        headers={"X-WorkPilot-Scheduler-Token": TEST_TOKEN},
    )

    assert response.status_code == 503


def test_valid_token_runs_worker_and_closes_session(
    client, monkeypatch
):
    configure_secret(monkeypatch)

    class FakeSession:
        closed = False

        def close(self):
            self.closed = True

    fake_db = FakeSession()
    worker_calls = []

    monkeypatch.setattr(
        quotation_scheduler,
        "SessionLocal",
        lambda: fake_db,
    )

    def fake_worker(db):
        worker_calls.append(db)
        return {
            "processed": 2,
            "created": 1,
            "cancelled": 1,
            "existing": 0,
        }

    monkeypatch.setattr(
        quotation_scheduler,
        "process_due_followups",
        fake_worker,
    )

    response = client.post(
        "/api/v1/internal/quotation-followups/run",
        headers={"X-WorkPilot-Scheduler-Token": TEST_TOKEN},
    )

    assert response.status_code == 200
    assert response.json() == {
        "processed": 2,
        "created": 1,
        "cancelled": 1,
        "existing": 0,
    }
    assert worker_calls == [fake_db]
    assert fake_db.closed is True
