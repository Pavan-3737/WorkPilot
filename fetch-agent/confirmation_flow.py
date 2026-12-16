"""Bounded, per-sender state for the simulated repair confirmation flow."""

from __future__ import annotations

import re
import hashlib
import unicodedata
import threading
import time
from collections import OrderedDict
from copy import deepcopy
from typing import Any

MAX_SESSIONS = 256
SESSION_TTL_SECONDS = 30 * 60


class ConfirmationSessionStore:
    """Keep bounded repair state scoped to a sender and unique request reference."""

    def __init__(self, *, max_sessions: int = MAX_SESSIONS, ttl_seconds: float = SESSION_TTL_SECONDS):
        self.max_sessions = max_sessions
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        self._sessions: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()

    def get(self, session_id: str | None) -> dict[str, Any] | None:
        if not session_id:
            return None
        now = time.monotonic()
        with self._lock:
            self._expire(now)
            entry = self._sessions.get(session_id)
            if entry is None:
                return None
            self._sessions.move_to_end(session_id)
            return deepcopy(entry[1])

    def set(self, session_id: str | None, state: dict[str, Any]) -> bool:
        if not session_id or len(session_id) > 256:
            return False
        now = time.monotonic()
        with self._lock:
            self._expire(now)
            self._sessions[session_id] = (now, deepcopy(state))
            self._sessions.move_to_end(session_id)
            while len(self._sessions) > self.max_sessions:
                self._sessions.popitem(last=False)
        return True

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()

    def count(self) -> int:
        now = time.monotonic()
        with self._lock:
            self._expire(now)
            return len(self._sessions)

    def _expire(self, now: float) -> None:
        expired = [
            session_id
            for session_id, (updated_at, _state) in self._sessions.items()
            if now - updated_at > self.ttl_seconds
        ]
        for session_id in expired:
            self._sessions.pop(session_id, None)


def classify_reply_with_branch(text: str) -> tuple[str | None, str]:
    """Classify a clear action and return a safe branch label for diagnostics."""
    normalized = normalize_intent_text(text)

    if re.search(r"\b(don t|do not|not) (want to )?(cancel|stop)\b", normalized):
        return None, "negated_cancel_guard"
    if re.search(r"\b(no|don t|do not|not)\b.*\b(another|different|other)\b.*\b(time|appointment)\b", normalized):
        return None, "negated_alternative_guard"
    if re.search(r"\b(no|not|never|don t|do not)\b.*\byes i want this appointment$", normalized):
        return None, "negated_acceptance_guard"

    if re.search(r"\b(cancel|canceled|cancelled|stop|withdraw)\b", normalized):
        return "cancel", "cancel_keyword"
    if (
        ("another" in normalized and ("time" in normalized or "appointment" in normalized))
        or "different time" in normalized
        or "other time" in normalized
        or "show alternatives" in normalized
        or "show me alternatives" in normalized
    ):
        return "another_time", "alternative_phrase"
    if normalized in {
        "yes",
        "yes please",
        "yes i want this appointment",
        "i want this appointment",
        "i would like this appointment",
        "yes i would like this appointment",
        "accept",
        "confirm",
        "confirm this appointment",
        "please confirm this appointment",
    }:
        return "accept", "accept_exact_phrase"
    if normalized.endswith(" yes i want this appointment"):
        return "accept", "accept_phrase_suffix"
    if re.fullmatch(
        r"(yes )?(please )?confirm( (the |this |my )?appointment)?",
        normalized,
    ):
        return "accept", "accept_confirm_pattern"
    return None, "no_match"


def classify_reply(text: str) -> str | None:
    """Classify clear customer actions; return None for unclear or time choices."""
    return classify_reply_with_branch(text)[0]


def normalize_intent_text(text: str) -> str:
    """Normalize visible and invisible formatting while preserving phrase boundaries."""
    # Accept intent phrases whether callers removed the reference or pass the
    # customer's full reply. Strip Unicode format characters (for example,
    # zero-width marks) that chat clients can insert inside otherwise plain text.
    text = unicodedata.normalize("NFKC", text or "")
    text = "".join(
        character
        for character in text
        if unicodedata.category(character) != "Cf"
        and not unicodedata.category(character).startswith("M")
    )
    text = re.sub(r"\bWP-[A-F0-9]{12}\b", " ", text, flags=re.IGNORECASE)
    normalized = re.sub(r"[^a-z0-9 ]+", " ", text.casefold())
    return " ".join(normalized.split())


def intent_fingerprint(text: str) -> str:
    """Short hash of normalized intent input for diagnostics, never raw text."""
    return hashlib.sha256(normalize_intent_text(text).encode("utf-8")).hexdigest()[:12]


_SAFE_INTENT_TOKENS = {
    "yes", "no", "i", "want", "would", "like", "this", "that", "my", "the",
    "appointment", "time", "please", "confirm", "accept", "another", "different",
    "other", "show", "me", "alternatives", "available", "cancel", "canceled",
    "cancelled", "stop", "withdraw", "do", "not", "don", "to",
}


def intent_diagnostic(text: str) -> dict[str, int | str]:
    """Return message lengths and an allowlisted normalized shape, never raw text."""
    normalized = normalize_intent_text(text)
    safe_shape = " ".join(
        token if token in _SAFE_INTENT_TOKENS else "[redacted]"
        for token in normalized.split()
    )
    return {
        "message_chars": len(text or ""),
        "normalized_chars": len(normalized),
        "normalized_shape": safe_shape[:160],
    }


def sender_fingerprint(session_id: str | None) -> str:
    """Return a short, non-reversible log identifier without exposing the sender."""
    if not session_id:
        return "missing"
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:12]


def looks_like_new_repair_request(text: str) -> bool:
    normalized = (text or "").casefold()
    indicators = (
        "washing machine", "washer", "air conditioner", " ac ", "plumbing", "plumber",
        "repair", "leaking", "leak ", "tap", "sink", "drain", "not working",
        "not cooling", "broken", "issue with", "problem with",
    )
    padded = f" {normalized} "
    return any(indicator in padded for indicator in indicators)
