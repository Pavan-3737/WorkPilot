"""Availability lookup over the clearly simulated appointment dataset."""

import hashlib
import json
import os
import re
import tempfile
import ctypes
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
_SUPPORTED_SERVICES = frozenset({"washing_machine", "air_conditioner", "plumbing"})
_SCHEDULE_VERSION_RE = re.compile(r"[a-f0-9]{64}\Z")


class ScheduleUnavailableError(RuntimeError):
    """Schedule data could not be validated or loaded safely."""


@dataclass(frozen=True)
class ScheduleSnapshot:
    """Validated immutable schedule patterns identified by a content hash."""

    version: str
    service_times: tuple[tuple[str, time], ...]

    def slots_for(self, service: str, start_date: date) -> list[str]:
        service_key = service.casefold()
        return [
            datetime.combine(start_date + timedelta(days=offset), slot_time).isoformat(timespec="minutes")
            for offset in range(7)
            for slot_service, slot_time in self.service_times
            if slot_service == service_key
        ]


def _validated_snapshot(raw: bytes) -> tuple[ScheduleSnapshot, bytes]:
    try:
        document = json.loads(raw.decode("utf-8"))
        slots = document["slots"]
        if not isinstance(document, dict) or not isinstance(slots, list):
            raise ValueError
        schedule_pairs: set[tuple[str, time]] = set()
        for slot in slots:
            if not isinstance(slot, dict):
                raise ValueError
            starts_at = datetime.fromisoformat(slot["starts_at"])
            services = slot["services"]
            if starts_at.tzinfo is not None or not isinstance(services, list) or not services:
                raise ValueError
            for service in services:
                if not isinstance(service, str) or service.casefold() not in _SUPPORTED_SERVICES:
                    raise ValueError
                schedule_pairs.add((service.casefold(), starts_at.time()))
        if not schedule_pairs:
            raise ValueError
        canonical = json.dumps(
            document, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError, OverflowError):
        raise ScheduleUnavailableError("Simulated availability data is unavailable.") from None
    version = hashlib.sha256(canonical).hexdigest()
    snapshot = ScheduleSnapshot(version, tuple(sorted(schedule_pairs)))
    return snapshot, canonical


def _atomic_replace(source: str, destination: Path) -> None:
    if os.name == "nt":
        move_file_ex = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
        move_file_ex.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        move_file_ex.restype = ctypes.c_int
        flags = 0x1 | 0x8  # MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH
        if not move_file_ex(source, str(destination), flags):
            error = ctypes.get_last_error()
            raise OSError(error, "Atomic schedule publication failed.")
        return
    os.replace(source, destination)
    directory_fd = os.open(destination.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def publish_schedule_snapshot(source_path: Path, artifact_dir: Path) -> ScheduleSnapshot:
    """Validate and durably publish an immutable schedule artifact atomically."""
    try:
        snapshot, canonical = _validated_snapshot(source_path.read_bytes())
        artifact_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination = artifact_dir / f"{snapshot.version}.json"
        if destination.exists():
            existing, _ = _validated_snapshot(destination.read_bytes())
            if existing.version != snapshot.version:
                raise ScheduleUnavailableError("Simulated availability data is unavailable.")
            return existing
        fd, temporary_name = tempfile.mkstemp(prefix=".schedule-", suffix=".tmp", dir=artifact_dir)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(canonical)
                stream.flush()
                os.fsync(stream.fileno())
            written, _ = _validated_snapshot(Path(temporary_name).read_bytes())
            if written.version != snapshot.version:
                raise ScheduleUnavailableError("Simulated availability data is unavailable.")
            _atomic_replace(temporary_name, destination)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)
        # Reload and verify the published path before its version can be activated.
        return load_published_schedule(artifact_dir, snapshot.version)
    except ScheduleUnavailableError:
        raise
    except OSError:
        raise ScheduleUnavailableError("Simulated availability data is unavailable.") from None


def load_published_schedule(artifact_dir: Path, version: str) -> ScheduleSnapshot:
    """Load and hash-check one immutable published schedule artifact."""
    if not isinstance(version, str) or not _SCHEDULE_VERSION_RE.fullmatch(version):
        raise ScheduleUnavailableError("Simulated availability data is unavailable.")
    try:
        snapshot, _ = _validated_snapshot((artifact_dir / f"{version}.json").read_bytes())
    except OSError:
        raise ScheduleUnavailableError("Simulated availability data is unavailable.") from None
    if snapshot.version != version:
        raise ScheduleUnavailableError("Simulated availability data is unavailable.")
    return snapshot


def _same_slot(requested: str, slot: str) -> bool:
    """Compare ISO slots with ISO or common month/day/time requests."""
    requested_time = None
    cleaned = requested.strip().rstrip(".,")
    cleaned = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", cleaned, flags=re.IGNORECASE)
    try:
        requested_time = datetime.fromisoformat(cleaned)
    except ValueError:
        for fmt in (
            "%B %d at %I %p",
            "%B %d at %I:%M %p",
            "%B %d %Y at %I %p",
            "%B %d %Y at %I:%M %p",
            "%B %d, %Y at %I %p",
            "%B %d, %Y at %I:%M %p",
            "%B %d, %Y, at %I %p",
            "%B %d, %Y, at %I:%M %p",
            "%A, %B %d, %Y at %I %p",
            "%A, %B %d, %Y at %I:%M %p",
            "%b %d at %I %p",
            "%b %d at %I:%M %p",
            "%b %d %Y at %I %p",
            "%b %d %Y at %I:%M %p",
            "%b %d, %Y at %I %p",
            "%b %d, %Y at %I:%M %p",
            "%b %d, %Y, at %I %p",
            "%b %d, %Y, at %I:%M %p",
        ):
            try:
                requested_time = datetime.strptime(cleaned, fmt)
                break
            except ValueError:
                continue

    try:
        slot_time = datetime.fromisoformat(slot)
    except ValueError:
        return False
    if requested_time is None:
        return False

    same_date_time = (
        requested_time.month,
        requested_time.day,
        requested_time.hour,
        requested_time.minute,
    ) == (
        slot_time.month,
        slot_time.day,
        slot_time.hour,
        slot_time.minute,
    )
    return same_date_time and (
        requested_time.year == 1900 or requested_time.year == slot_time.year
    )


def _upcoming_service_slots(
    service: str, start_date: date, *, snapshot: ScheduleSnapshot | None = None
) -> list[str]:
    """Apply the demo service/time patterns to dates starting today."""
    active_snapshot = snapshot or load_source_schedule()
    return active_snapshot.slots_for(service, start_date)


def load_source_schedule(source_path: Path | None = None) -> ScheduleSnapshot:
    path = source_path or DATA_DIR / "availability.simulated.json"
    try:
        snapshot, _ = _validated_snapshot(path.read_bytes())
        return snapshot
    except ScheduleUnavailableError:
        raise
    except OSError:
        raise ScheduleUnavailableError("Simulated availability data is unavailable.") from None


def check_availability(
    request,
    *,
    now: datetime | None = None,
    snapshot: ScheduleSnapshot | None = None,
) -> dict:
    now = now or datetime.now()
    if now.tzinfo is not None:
        now = now.astimezone().replace(tzinfo=None)
    service_slots = _upcoming_service_slots(request.service, now.date(), snapshot=snapshot)
    requested = request.preferred_time or None
    requested_slots = {
        slot for slot in service_slots if requested and _same_slot(requested, slot)
    }
    matching_slot = next(
        (
            slot for slot in requested_slots
            if datetime.fromisoformat(slot) > now
        ),
        None,
    )
    is_available = matching_slot is not None
    alternatives = []
    for slot in sorted(set(service_slots), key=datetime.fromisoformat):
        slot_time = datetime.fromisoformat(slot)
        if slot_time <= now or slot in requested_slots:
            continue
        alternatives.append(slot)
        if len(alternatives) == 3:
            break
    return {
        "requested_time": requested,
        "requested_time_available": is_available,
        "suggested_alternatives": alternatives,
        "simulated": True,
        "label": "SIMULATED AVAILABILITY — no live calendar is connected",
    }
