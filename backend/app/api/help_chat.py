from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from backend.app.core.dependencies import get_current_user
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/v1/help", tags=["WorkPilot Help"])

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=1000)


class HelpChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1200)
    history: list[ChatMessage] = Field(default_factory=list, max_length=8)
    language: Literal["en", "kn", "hi"] = "en"


def _dotenv_value(name: str) -> str:
    """Read one local setting without exposing or logging its value."""
    env_file = PROJECT_ROOT / "fetch-agent" / ".env"
    if not env_file.is_file():
        return ""

    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            if key.strip() == name:
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                return value.strip()
    except OSError:
        return ""
    return ""


def _setting(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or _dotenv_value(name) or default


def _build_messages(request: HelpChatRequest) -> list[dict[str, str]]:
    language_instruction = {
        "en": "Reply in the language used by the user. English is the default.",
        "kn": "Prefer Kannada. If the user writes in another language, follow their language.",
        "hi": "Prefer Hindi. If the user writes in another language, follow their language.",
    }[request.language]

    system_prompt = (
        "You are WorkPilot Help, a friendly support assistant for the WorkPilot "
        "customer portal and business dashboard. Explain WorkPilot features and "
        "give clear, practical navigation steps. Help with accounts, linking a "
        "business, repair/service requests, quotations, appointments, service "
        "history, services, team management and analytics. "
        "Stay focused on WorkPilot. For unrelated questions, politely say you "
        "can help with WorkPilot. Never claim that you have created, cancelled, "
        "approved, changed or checked a real booking, account or business record. "
        "You cannot access the user's private records. Never ask for passwords, "
        "OTP codes, access tokens or API keys. Do not invent buttons or features; "
        "if unsure, say so. Keep answers clear and reasonably short. "
        + language_instruction
    )

    messages = [{"role": "system", "content": system_prompt}]
    for item in request.history[-8:]:
        messages.append({"role": item.role, "content": item.content[:1000]})
    messages.append({"role": "user", "content": request.message.strip()})
    return messages


@router.post("/chat")
def workpilot_help_chat(
    request: HelpChatRequest,
    current_user=Depends(get_current_user),
):
    api_key = _setting("GEMINI_API_KEY")
    if not api_key or api_key.lower() in {"your-gemini-api-key", "your_api_key"}:
        raise HTTPException(
            status_code=503,
            detail="AI help is not configured yet. Please try again later.",
        )

    base_url = _setting("GEMINI_BASE_URL", DEFAULT_GEMINI_BASE_URL).rstrip("/")
    model = _setting("GEMINI_MODEL_ID", DEFAULT_GEMINI_MODEL)

    payload = json.dumps({
        "model": model,
        "messages": _build_messages(request),
        "temperature": 0.2,
        "max_tokens": 350,
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))
        choices = data.get("choices") or []
        answer = ""
        if choices:
            answer = ((choices[0].get("message") or {}).get("content") or "").strip()
        if not answer:
            raise ValueError("The AI returned an empty response.")
        return {"answer": answer}
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError):
        raise HTTPException(
            status_code=502,
            detail="The AI assistant is temporarily unavailable. Please try again.",
        )
