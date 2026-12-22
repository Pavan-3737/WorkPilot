import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.api import help_chat


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return json.dumps({
            "choices": [{
                "message": {"content": "Open Requests from your dashboard."}
            }]
        }).encode("utf-8")


def make_app():
    app = FastAPI()
    app.include_router(help_chat.router)
    return app


def test_help_chat_requires_authentication():
    app = make_app()
    client = TestClient(app)

    response = client.post(
        "/api/v1/help/chat",
        json={"message": "How do I view my requests?", "language": "en"},
    )

    assert response.status_code == 401


def test_help_chat_returns_gemini_answer_for_authenticated_user(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL_ID", "gemini-test")
    monkeypatch.setattr(
        help_chat.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(),
    )

    app = make_app()
    app.dependency_overrides[help_chat.get_current_user] = lambda: object()
    client = TestClient(app)

    response = client.post(
        "/api/v1/help/chat",
        json={
            "message": "How do I view my requests?",
            "history": [],
            "language": "en",
        },
    )

    assert response.status_code == 200
    assert response.json()["answer"] == "Open Requests from your dashboard."


def test_help_chat_rejects_oversized_message():
    app = make_app()
    app.dependency_overrides[help_chat.get_current_user] = lambda: object()
    client = TestClient(app)

    response = client.post(
        "/api/v1/help/chat",
        json={"message": "x" * 1300, "language": "en"},
    )

    assert response.status_code == 422
