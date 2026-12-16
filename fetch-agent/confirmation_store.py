"""Persistent storage primitives for WorkPilot confirmation state.

This module deliberately does not read environment variables or credential
files. The application must provide a stable HMAC key when constructing a
store. SQLite is accessed through a connection-per-operation interface so a
future PostgreSQL adapter can implement the same contract.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Protocol, TypeVar

SESSION_TTL_SECONDS = 30 * 60
MAX_SESSIONS = 256
CURRENT_SENDER_KEY_VERSION = 1
_REQUEST_REF_RE = re.compile(r"WP-[A-F0-9]{12}", re.IGNORECASE)
_VALID_STATUSES = {
    "awaiting_customer_decision",
    "awaiting_time_selection",
    "pending_business_confirmation",
    "cancelled",
}
_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_T = TypeVar("_T")


class ConfirmationStorageError(RuntimeError):
    """Safe public storage error; messages never contain SQL or file paths."""


class ConfirmationConfigurationError(ConfirmationStorageError):
    """Persistent confirmation storage is missing a valid runtime setting."""


class DuplicateConfirmationError(ConfirmationStorageError):
    """A live record already exists for this sender and request reference."""


class ConfirmationCapacityError(ConfirmationStorageError):
    """The configured active-record cap has been reached."""


class ConfirmationNotFoundError(ConfirmationStorageError):
    """The sender/reference pair has no unexpired confirmation state."""


class ConfirmationConflictError(ConfirmationStorageError):
    """A state transition could not be applied to the current record version."""


class ScheduleVersionConflictError(ConfirmationConflictError):
    """The supplied immutable schedule is no longer the active schedule."""


@dataclass(frozen=True)
class ConfirmationRecord:
    """A stored confirmation state without the customer's raw sender address."""

    request_ref: str
    state: dict[str, Any]
    version: int
    created_at: datetime
    updated_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class TransitionDecision:
    """Result of a pure transition callback executed inside a write transaction.

    Set ``state`` to ``None`` for a read-only/no-op decision. ``value`` carries
    a small domain result back to the caller and is never persisted.
    """

    state: dict[str, Any] | None
    value: Any = None


@dataclass(frozen=True)
class TransitionResult:
    record: ConfirmationRecord
    changed: bool
    value: Any = None


class ConfirmationStore(Protocol):
    """Backend-neutral operations needed by the confirmation workflow."""

    def create(
        self,
        sender_id: str,
        request_ref: str,
        state: dict[str, Any],
        *,
        expected_schedule_version: str | None = None,
    ) -> ConfirmationRecord: ...

    def activate_schedule_version(self, version: str | None) -> None: ...

    def active_schedule_version(self) -> str | None: ...

    def get(self, sender_id: str, request_ref: str) -> ConfirmationRecord | None: ...

    def transition(
        self,
        sender_id: str,
        request_ref: str,
        transform: Callable[[dict[str, Any]], TransitionDecision],
        *,
        expected_schedule_version: str | None = None,
    ) -> TransitionResult: ...

    def count_active(self) -> int: ...

    def prune_expired(self) -> int: ...

    def close(self) -> None: ...


class SQLiteConfirmationStore:
    """SQLite adapter using HMAC sender keys and transactional transitions.

    ``db_path`` must name a persistent local file, not ``:memory:`` or a network
    share. ``hmac_key`` must be a stable key of at least 32 bytes. This class
    never reads or logs the key or raw sender IDs.
    """

    def __init__(
        self,
        db_path: str | os.PathLike[str],
        *,
        hmac_key: bytes,
        ttl_seconds: int = SESSION_TTL_SECONDS,
        max_sessions: int = MAX_SESSIONS,
        busy_timeout_seconds: float = 5.0,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(hmac_key, bytes) or len(hmac_key) < 32:
            raise ValueError("The confirmation storage HMAC key must be at least 32 bytes.")
        if ttl_seconds <= 0 or max_sessions <= 0 or busy_timeout_seconds <= 0:
            raise ValueError("Storage limits and timeouts must be positive.")
        raw_path = os.fspath(db_path)
        if raw_path == ":memory:":
            raise ValueError("Confirmation storage requires a persistent SQLite file.")

        try:
            self._db_path = Path(raw_path).expanduser().resolve()
            self._db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                file_descriptor = os.open(
                    self._db_path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                    0o600,
                )
            except FileExistsError:
                pass
            else:
                os.close(file_descriptor)
        except OSError:
            raise ConfirmationStorageError(
                "Confirmation storage is unavailable."
            ) from None

        self._hmac_key = bytes(hmac_key)
        self._ttl = timedelta(seconds=ttl_seconds)
        self._max_sessions = max_sessions
        self._busy_timeout_seconds = busy_timeout_seconds
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._closed = False
        self._close_lock = threading.Lock()
        self._initialize()

    @property
    def database_path(self) -> Path:
        """Return the configured local database path for adjacent artifacts."""
        return self._db_path

    def activate_schedule_version(self, version: str | None) -> None:
        if version is not None and (
            not isinstance(version, str)
            or len(version) != 64
            or re.fullmatch(r"[a-f0-9]{64}", version) is None
        ):
            raise ValueError("A valid schedule version is required.")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE active_schedule_version SET version = ? WHERE singleton_id = 1",
                (version,),
            )
            if cursor.rowcount != 1:
                raise ConfirmationStorageError("Confirmation storage is unavailable.")

    def active_schedule_version(self) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT version FROM active_schedule_version WHERE singleton_id = 1"
            ).fetchone()
            if row is None:
                raise ConfirmationStorageError("Confirmation storage is unavailable.")
            return row[0]

    def create(
        self,
        sender_id: str,
        request_ref: str,
        state: dict[str, Any],
        *,
        expected_schedule_version: str | None = None,
    ) -> ConfirmationRecord:
        """Persist a proposal before its reference is shown to the customer."""
        sender_key = self._sender_key(sender_id)
        reference = self._normalize_reference(request_ref)
        encoded_state, status = self._encode_state(state)
        now = self._now()
        now_us = self._to_epoch_us(now)
        expires_us = self._to_epoch_us(now + self._ttl)

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if expected_schedule_version is not None:
                self._check_schedule_version(connection, expected_schedule_version)
            self._delete_expired(connection, now_us)
            existing = connection.execute(
                "SELECT 1 FROM confirmation_requests "
                "WHERE sender_key = ? AND request_ref = ?",
                (sender_key, reference),
            ).fetchone()
            if existing:
                raise DuplicateConfirmationError(
                    "A confirmation request with this reference already exists."
                )
            active_count = connection.execute(
                "SELECT COUNT(*) FROM confirmation_requests "
                "WHERE expires_at_us > ? AND status != 'cancelled'",
                (now_us,),
            ).fetchone()[0]
            if active_count >= self._max_sessions:
                raise ConfirmationCapacityError(
                    "Confirmation storage is at capacity."
                )
            connection.execute(
                "INSERT INTO confirmation_requests "
                "(sender_key, sender_key_version, request_ref, status, state_json, "
                "version, created_at_us, updated_at_us, expires_at_us) "
                "VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)",
                (
                    sender_key,
                    CURRENT_SENDER_KEY_VERSION,
                    reference,
                    status,
                    encoded_state,
                    now_us,
                    now_us,
                    expires_us,
                ),
            )
            return self._record_from_row(
                {
                    "request_ref": reference,
                    "status": status,
                    "state_json": encoded_state,
                    "version": 1,
                    "created_at_us": now_us,
                    "updated_at_us": now_us,
                    "expires_at_us": expires_us,
                }
            )

    def get(self, sender_id: str, request_ref: str) -> ConfirmationRecord | None:
        """Return a deep-decoded record only if it has not expired."""
        sender_key = self._sender_key(sender_id)
        reference = self._normalize_reference(request_ref)
        now_us = self._to_epoch_us(self._now())
        with self._connection() as connection:
            row = connection.execute(
                "SELECT request_ref, state_json, version, created_at_us, "
                "updated_at_us, expires_at_us, status FROM confirmation_requests "
                "WHERE sender_key = ? AND request_ref = ? AND expires_at_us > ?",
                (sender_key, reference, now_us),
            ).fetchone()
            return self._record_from_row(row) if row else None

    def transition(
        self,
        sender_id: str,
        request_ref: str,
        transform: Callable[[dict[str, Any]], TransitionDecision],
        *,
        expected_schedule_version: str | None = None,
    ) -> TransitionResult:
        """Read, validate, and update one record atomically.

        The callback runs after SQLite has acquired its write lock. It must be
        deterministic and must not make network calls or perform other I/O.
        SQLite's write transaction serializes competing accept/cancel actions;
        the version predicate is an additional stale-write safeguard.
        """
        sender_key = self._sender_key(sender_id)
        reference = self._normalize_reference(request_ref)

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if expected_schedule_version is not None:
                self._check_schedule_version(connection, expected_schedule_version)
            # Read the authoritative clock only after acquiring SQLite's write
            # lock so a request expiring while this operation waits stays expired.
            now = self._now()
            now_us = self._to_epoch_us(now)
            expires_us = self._to_epoch_us(now + self._ttl)
            row = connection.execute(
                "SELECT request_ref, state_json, version, created_at_us, "
                "updated_at_us, expires_at_us, status FROM confirmation_requests "
                "WHERE sender_key = ? AND request_ref = ? AND expires_at_us > ?",
                (sender_key, reference, now_us),
            ).fetchone()
            if row is None:
                raise ConfirmationNotFoundError(
                    "No unexpired confirmation request was found."
                )

            current = self._record_from_row(row)
            decision = transform(current.state)
            if not isinstance(decision, TransitionDecision):
                raise TypeError("A transition callback must return TransitionDecision.")
            # Cancellation is terminal. Repeated terminal actions do not write
            # the row again or slide its expiry forward indefinitely.
            if current.state.get("status") == "cancelled" and decision.state is not None:
                return TransitionResult(
                    current,
                    changed=False,
                    value=decision.value,
                )
            if decision.state is None:
                return TransitionResult(current, changed=False, value=decision.value)

            encoded_state, status = self._encode_state(decision.state)
            cursor = connection.execute(
                "UPDATE confirmation_requests SET status = ?, state_json = ?, "
                "version = version + 1, updated_at_us = ?, expires_at_us = ? "
                "WHERE sender_key = ? AND request_ref = ? AND version = ? "
                "AND expires_at_us > ?",
                (
                    status,
                    encoded_state,
                    now_us,
                    expires_us,
                    sender_key,
                    reference,
                    current.version,
                    now_us,
                ),
            )
            if cursor.rowcount != 1:
                raise ConfirmationConflictError(
                    "The confirmation request changed during the transition."
                )
            updated = ConfirmationRecord(
                request_ref=reference,
                state=json.loads(encoded_state),
                version=current.version + 1,
                created_at=current.created_at,
                updated_at=now,
                expires_at=now + self._ttl,
            )
            return TransitionResult(updated, changed=True, value=decision.value)

    def count_active(self) -> int:
        """Count unexpired rows without exposing their sender identities."""
        now_us = self._to_epoch_us(self._now())
        with self._connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*) FROM confirmation_requests "
                "WHERE expires_at_us > ? AND status != 'cancelled'",
                (now_us,),
            ).fetchone()
            return int(row[0])

    def prune_expired(self) -> int:
        """Delete expired rows and return the number removed."""
        now_us = self._to_epoch_us(self._now())
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self._delete_expired(connection, now_us)

    def close(self) -> None:
        """Mark this adapter closed; connections are otherwise per-operation."""
        with self._close_lock:
            self._closed = True

    def _initialize(self) -> None:
        try:
            with self._connection() as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA synchronous = FULL")
                migrations = sorted(_MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))
                migration_versions = [int(path.name[:4]) for path in migrations]
                latest_version = max(migration_versions, default=0)
                if latest_version < 1 or migration_versions != list(
                    range(1, latest_version + 1)
                ):
                    raise ConfirmationStorageError(
                        "Confirmation database migrations are incomplete."
                    )
                connection.execute("BEGIN IMMEDIATE")
                current_version = int(
                    connection.execute("PRAGMA user_version").fetchone()[0]
                )
                if current_version > latest_version:
                    raise ConfirmationStorageError(
                        "Confirmation database schema is newer than this application."
                    )
                for migration in migrations:
                    version = int(migration.name[:4])
                    if version <= current_version:
                        continue
                    script = migration.read_text(encoding="utf-8")
                    self._execute_script(connection, script)
                    connection.execute(f"PRAGMA user_version = {version}")
                # Remove expired records on startup while retaining every
                # unexpired row for restart recovery.
                self._delete_expired(connection, self._to_epoch_us(self._now()))
                connection.commit()
            if os.name != "nt":
                os.chmod(self._db_path, 0o600)
        except ConfirmationStorageError:
            raise
        except (OSError, sqlite3.Error):
            raise ConfirmationStorageError(
                "Confirmation storage could not be initialized."
            ) from None

    @staticmethod
    def _execute_script(connection: sqlite3.Connection, script: str) -> None:
        statement_buffer = ""
        for line in script.splitlines():
            statement_buffer += line + "\n"
            if sqlite3.complete_statement(statement_buffer):
                if statement_buffer.strip():
                    connection.execute(statement_buffer)
                statement_buffer = ""
        if statement_buffer.strip():
            raise ConfirmationStorageError(
                "Confirmation database migration is incomplete."
            )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with self._close_lock:
            if self._closed:
                raise ConfirmationStorageError(
                    "Confirmation storage is unavailable."
                )
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                self._db_path,
                timeout=self._busy_timeout_seconds,
                isolation_level=None,
            )
            connection.row_factory = sqlite3.Row
            connection.execute(
                f"PRAGMA busy_timeout = {int(self._busy_timeout_seconds * 1000)}"
            )
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA synchronous = FULL")
            yield connection
            if connection.in_transaction:
                connection.commit()
        except sqlite3.Error:
            if connection is not None and connection.in_transaction:
                connection.rollback()
            raise ConfirmationStorageError(
                "Confirmation storage is temporarily unavailable."
            ) from None
        except Exception:
            if connection is not None and connection.in_transaction:
                connection.rollback()
            raise
        finally:
            if connection is not None:
                connection.close()

    def _sender_key(self, sender_id: str) -> str:
        if not isinstance(sender_id, str):
            raise ValueError("A sender identity is required.")
        canonical_sender = sender_id.strip().casefold()
        if not canonical_sender or len(canonical_sender) > 256:
            raise ValueError("A valid sender identity is required.")
        return hmac.new(
            self._hmac_key,
            canonical_sender.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def _check_schedule_version(
        connection: sqlite3.Connection, expected_version: str
    ) -> None:
        if (
            not isinstance(expected_version, str)
            or re.fullmatch(r"[a-f0-9]{64}", expected_version) is None
        ):
            raise ValueError("A valid schedule version is required.")
        row = connection.execute(
            "SELECT version FROM active_schedule_version WHERE singleton_id = 1"
        ).fetchone()
        if row is None or row[0] != expected_version:
            raise ScheduleVersionConflictError(
                "The simulated schedule changed. Please refresh availability."
            )

    @staticmethod
    def _normalize_reference(request_ref: str) -> str:
        if not isinstance(request_ref, str):
            raise ValueError("A valid request reference is required.")
        reference = request_ref.strip().upper()
        if not _REQUEST_REF_RE.fullmatch(reference):
            raise ValueError("A valid request reference is required.")
        return reference

    @staticmethod
    def _encode_state(state: dict[str, Any]) -> tuple[str, str]:
        if not isinstance(state, dict):
            raise ValueError("Confirmation state must be an object.")
        status = state.get("status")
        if status not in _VALID_STATUSES:
            raise ValueError("Confirmation state has an invalid status.")
        try:
            encoded = json.dumps(
                state,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError):
            raise ValueError("Confirmation state cannot be serialized.") from None
        return encoded, status

    @classmethod
    def _record_from_row(cls, row: sqlite3.Row | dict[str, Any]) -> ConfirmationRecord:
        try:
            state = json.loads(row["state_json"])
            if (
                not isinstance(state, dict)
                or state.get("status") not in _VALID_STATUSES
                or row["status"] != state.get("status")
            ):
                raise ValueError("invalid state")
            return ConfirmationRecord(
                request_ref=row["request_ref"],
                state=state,
                version=int(row["version"]),
                created_at=cls._from_epoch_us(row["created_at_us"]),
                updated_at=cls._from_epoch_us(row["updated_at_us"]),
                expires_at=cls._from_epoch_us(row["expires_at_us"]),
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            raise ConfirmationStorageError(
                "Confirmation storage contains an unreadable record."
            ) from None

    @staticmethod
    def _now_from_clock(clock: Callable[[], datetime]) -> datetime:
        current = clock()
        if not isinstance(current, datetime):
            raise ValueError("The storage clock must return a datetime.")
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return current.astimezone(timezone.utc)

    def _now(self) -> datetime:
        return self._now_from_clock(self._clock)

    @staticmethod
    def _to_epoch_us(value: datetime) -> int:
        return int(value.timestamp() * 1_000_000)

    @staticmethod
    def _from_epoch_us(value: int) -> datetime:
        return datetime.fromtimestamp(value / 1_000_000, tz=timezone.utc)

    @staticmethod
    def _delete_expired(connection: sqlite3.Connection, now_us: int) -> int:
        cursor = connection.execute(
            "DELETE FROM confirmation_requests WHERE expires_at_us <= ?",
            (now_us,),
        )
        return cursor.rowcount


def confirmation_database_path(
    environ: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
    home: str | os.PathLike[str] | None = None,
    project_root: str | os.PathLike[str] | None = None,
) -> Path:
    """Resolve a persistent OS-state path or a trusted absolute override.

    The default is outside the source tree, which also keeps local databases
    out of OneDrive-synced project folders. An explicit path is intended for a
    persistent local deployment volume and is rejected if it is relative or
    inside this project.
    """
    env = os.environ if environ is None else environ
    current_platform = sys.platform if platform is None else platform
    home_path = Path(home) if home is not None else Path.home()
    project_path = (
        Path(project_root).expanduser().resolve()
        if project_root is not None
        else Path(__file__).resolve().parents[1]
    )
    configured_path = env.get("WORKPILOT_CONFIRMATION_DB", "").strip()

    if configured_path:
        database_path = Path(configured_path).expanduser()
        if not database_path.is_absolute():
            raise ConfirmationConfigurationError(
                "WORKPILOT_CONFIRMATION_DB must be an absolute persistent path."
            )
    elif current_platform == "win32":
        state_root = env.get("LOCALAPPDATA", "").strip()
        root = Path(state_root) if state_root else home_path / "AppData" / "Local"
        database_path = root / "WorkPilot" / "confirmation.sqlite3"
    elif current_platform == "darwin":
        database_path = (
            home_path / "Library" / "Application Support" / "WorkPilot" /
            "confirmation.sqlite3"
        )
    else:
        state_root = env.get("XDG_STATE_HOME", "").strip()
        state_path = Path(state_root) if state_root else None
        if state_path is not None and not state_path.is_absolute():
            state_path = None
        root = state_path or home_path / ".local" / "state"
        database_path = root / "workpilot" / "confirmation.sqlite3"

    try:
        resolved_path = database_path.resolve()
        resolved_path.relative_to(project_path)
    except ValueError:
        pass
    else:
        raise ConfirmationConfigurationError(
            "The confirmation database must be outside the project directory."
        )
    if any(
        re.match(r"^onedrive(?:$|[\s._-])", part.casefold())
        for part in resolved_path.parts
    ):
        raise ConfirmationConfigurationError(
            "The confirmation database cannot be stored in a synced OneDrive folder."
        )
    return resolved_path


def create_store_from_environment(
    environ: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
    home: str | os.PathLike[str] | None = None,
    project_root: str | os.PathLike[str] | None = None,
) -> SQLiteConfirmationStore:
    """Create SQLite storage using a hex-encoded process secret, without logging it."""
    env = os.environ if environ is None else environ
    encoded_key = env.get("WORKPILOT_CONFIRMATION_HMAC_KEY_HEX", "").strip()
    try:
        hmac_key = bytes.fromhex(encoded_key)
    except ValueError:
        raise ConfirmationConfigurationError(
            "The confirmation storage key configuration is invalid."
        ) from None
    if len(hmac_key) < 32:
        raise ConfirmationConfigurationError(
            "The confirmation storage key configuration is invalid."
        )

    database_path = confirmation_database_path(
        env,
        platform=platform,
        home=home,
        project_root=project_root,
    )
    return SQLiteConfirmationStore(database_path, hmac_key=hmac_key)
