from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
from typing import Any


@dataclass(frozen=True)
class LessonEvent:
    """Normalized representation of a single timetable lesson slot."""

    subject: str
    lesson_type: str
    start: datetime
    end: datetime
    room: str = ""
    teacher: str = ""
    raw_id: str = ""

    @property
    def start_iso(self) -> str:
        return self.start.isoformat()

    @property
    def end_iso(self) -> str:
        return self.end.isoformat()

    def compute_slot_key(self, grupa_id: str) -> str:
        """Stable slot identity excluding room and teacher."""
        payload = f"{grupa_id}|{self.subject}|{self.lesson_type}|{self.start_iso}|{self.end_iso}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def compute_source_hash(self) -> str:
        """Hash of all source fields from the university timetable."""
        payload = "|".join(
            [
                self.subject,
                self.lesson_type,
                self.start_iso,
                self.end_iso,
                self.room,
                self.teacher,
            ]
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class ProfileConfig:
    """Configuration for a single trusted user profile."""

    id: str
    label: str
    grupa_id: str
    calendar_id: str
    interval_hours: int = 4
    enabled: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any], default_interval_hours: int = 4) -> ProfileConfig:
        return cls(
            id=str(data["id"]).strip(),
            label=str(data.get("label") or data["id"]).strip(),
            grupa_id=str(data["grupa_id"]).strip(),
            calendar_id=str(data["calendar_id"]).strip(),
            interval_hours=int(data.get("interval_hours", default_interval_hours)),
            enabled=bool(data.get("enabled", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "grupa_id": self.grupa_id,
            "calendar_id": self.calendar_id,
            "interval_hours": self.interval_hours,
            "enabled": self.enabled,
        }


@dataclass
class SyncChange:
    """Single timetable change for Discord notification and reporting."""

    kind: str  # "added" | "updated" | "removed"
    subject: str
    lesson_type: str
    start: datetime
    room: str = ""
    details: str = ""
    end: datetime | None = None


@dataclass
class ProfileSyncResult:
    """Summary of synchronization for one profile."""

    profile_id: str
    label: str
    grupa_id: str
    skipped: bool = False
    skip_reason: str = ""
    added: int = 0
    updated: int = 0
    removed: int = 0
    ignored_deleted: int = 0
    unchanged: int = 0
    changes: list[SyncChange] = field(default_factory=list)
    error: str | None = None
