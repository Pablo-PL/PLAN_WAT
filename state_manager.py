from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from models import ProfileConfig

GOOGLE_COLOR_IDS = [str(i) for i in range(1, 12)]  # "1" .. "11"

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
DEFAULT_STATE_DIR = BASE_DIR / "state"


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> tuple[str, int, list[ProfileConfig]]:
    """Load timezone, default interval, and profiles from config.json."""
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    tz_name = str(raw.get("timezone", "Europe/Warsaw"))
    default_interval = int(raw.get("default_interval_hours", 4))
    profiles = [
        ProfileConfig.from_dict(item, default_interval_hours=default_interval)
        for item in raw.get("profiles", [])
    ]
    return tz_name, default_interval, profiles


def save_config(
    profiles: list[ProfileConfig],
    timezone_name: str = "Europe/Warsaw",
    default_interval_hours: int = 4,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> None:
    """Persist updated profile settings back to config.json (without secrets)."""
    payload = {
        "timezone": timezone_name,
        "default_interval_hours": default_interval_hours,
        "profiles": [p.to_dict() for p in profiles],
    }
    config_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def get_state_path(profile_id: str, state_dir: Path = DEFAULT_STATE_DIR) -> Path:
    return state_dir / f"{profile_id}.json"


def empty_state(profile_id: str, grupa_id: str) -> dict[str, Any]:
    return {
        "profile_id": profile_id,
        "grupa_id": grupa_id,
        "last_successful_sync": None,
        "subject_colors": {},
        "deleted_slots": [],
        "events": {},
        "pending_notifications": [],
        "recent_changes": [],
    }


def load_state(
    profile_id: str,
    grupa_id: str,
    state_dir: Path = DEFAULT_STATE_DIR,
) -> dict[str, Any]:
    """Load profile state from state/<profile_id>.json, or return a fresh state."""
    path = get_state_path(profile_id, state_dir)
    if not path.exists():
        return empty_state(profile_id, grupa_id)

    data = json.loads(path.read_text(encoding="utf-8"))
    state = empty_state(profile_id, grupa_id)
    state.update(data)
    state["profile_id"] = profile_id
    state["grupa_id"] = grupa_id
    state.setdefault("subject_colors", {})
    state.setdefault("deleted_slots", [])
    state.setdefault("events", {})
    state.setdefault("pending_notifications", [])
    state.setdefault("recent_changes", [])
    return state


def save_state(
    state: dict[str, Any],
    state_dir: Path = DEFAULT_STATE_DIR,
) -> Path:
    """Write profile state atomically to state/<profile_id>.json."""
    state_dir.mkdir(parents=True, exist_ok=True)
    path = get_state_path(state["profile_id"], state_dir)
    payload = json.dumps(state, indent=2, ensure_ascii=False) + "\n"
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=state_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise
    return path


def assign_subject_color(state: dict[str, Any], subject: str) -> str:
    """Deterministically assign and persist a Google Calendar colorId ('1'..'11') per subject."""
    colors: dict[str, str] = state.setdefault("subject_colors", {})
    if subject in colors and colors[subject] in GOOGLE_COLOR_IDS:
        return colors[subject]

    used = set(colors.values())
    for cid in GOOGLE_COLOR_IDS:
        if cid not in used:
            colors[subject] = cid
            return cid

    # All 11 colors already used: cycle deterministically based on existing count
    cid = GOOGLE_COLOR_IDS[len(colors) % len(GOOGLE_COLOR_IDS)]
    colors[subject] = cid
    return cid


def is_sync_due(
    state: dict[str, Any],
    interval_hours: int,
    now: datetime | None = None,
) -> bool:
    """Return True if interval_hours have elapsed since last_successful_sync (or never synced)."""
    last_sync_raw = state.get("last_successful_sync")
    if not last_sync_raw:
        return True

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    last_sync = datetime.fromisoformat(last_sync_raw)
    if last_sync.tzinfo is None:
        last_sync = last_sync.replace(tzinfo=timezone.utc)

    return (current - last_sync) >= timedelta(hours=max(1, interval_hours))
