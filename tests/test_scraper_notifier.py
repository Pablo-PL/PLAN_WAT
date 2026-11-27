from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from notifier import _split_message, format_discord_message
from models import SyncChange


# ---------------------------------------------------------------------------
# _split_message
# ---------------------------------------------------------------------------

def test_split_message_short():
    text = "krótka wiadomość"
    assert _split_message(text, limit=2000) == [text]


def test_split_message_long():
    line = "X" * 200
    text = "\n".join([line] * 15)  # 15 × 200 + 14 newlines = 3014 chars
    chunks = _split_message(text, limit=1900)
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk) <= 1900
    assert "\n".join(chunks) == text


# ---------------------------------------------------------------------------
# format_discord_message edge cases
# ---------------------------------------------------------------------------

def test_no_room_in_added():
    tz = timezone(timedelta(hours=1))
    changes = [SyncChange("added", "Fizyka", "Wykład", datetime(2026, 12, 1, 8, 0, tzinfo=tz), room="")]
    msg = format_discord_message("Anna", "WCY25KX2S1", changes)
    assert "s. " not in msg
    assert "➕ Fizyka (Wykład)" in msg


def test_weekday_polish_labels():
    tz = timezone(timedelta(hours=1))
    # 2026-11-30 is a Monday
    changes = [SyncChange("added", "X", "Y", datetime(2026, 11, 30, 10, 0, tzinfo=tz))]
    msg = format_discord_message("T", "GRP", changes)
    assert "pon." in msg

    # 2026-12-05 is a Saturday
    changes = [SyncChange("added", "X", "Y", datetime(2026, 12, 5, 10, 0, tzinfo=tz))]
    msg = format_discord_message("T", "GRP", changes)
    assert "sob." in msg


# ---------------------------------------------------------------------------
# scraper fixture loading
# ---------------------------------------------------------------------------

def test_load_fixture(tmp_path: Path):
    from scraper import load_events_from_fixture

    fixture = tmp_path / "test.json"
    fixture.write_text(
        json.dumps({
            "events": [
                {
                    "subject": "Testowy przedmiot",
                    "lesson_type": "w",
                    "start": "2026-12-03T10:00:00+01:00",
                    "end": "2026-12-03T11:35:00+01:00",
                    "room": "15",
                    "teacher": "dr X",
                }
            ]
        }),
        encoding="utf-8",
    )
    events = load_events_from_fixture(fixture, "Europe/Warsaw")
    assert len(events) == 1
    ev = events[0]
    assert ev.subject == "Testowy przedmiot"
    assert ev.lesson_type == "Wykład"   # normalized from "w"
    assert ev.room == "15"
    assert ev.start.tzinfo is not None


def test_normalize_lesson_types():
    from scraper import normalize_lesson_type
    assert normalize_lesson_type("w") == "Wykład"
    assert normalize_lesson_type("l") == "Laboratorium"
    assert normalize_lesson_type("ć") == "Ćwiczenia"
    assert normalize_lesson_type("") == "Zajęcia"
    assert normalize_lesson_type("Egzamin") == "Egzamin"


def test_mock_schedule_returns_events():
    from scraper import get_mock_events
    events = get_mock_events("WCY25KX2S0", "Europe/Warsaw")
    assert len(events) >= 3
    for ev in events:
        assert ev.subject
        assert ev.start < ev.end
        assert ev.start.tzinfo is not None


# ---------------------------------------------------------------------------
# slot_key colision between groups
# ---------------------------------------------------------------------------

def test_slot_key_differs_by_group():
    from models import LessonEvent
    tz = timezone(timedelta(hours=1))
    ev = LessonEvent(
        subject="Fizyka",
        lesson_type="Wykład",
        start=datetime(2026, 12, 1, 8, 0, tzinfo=tz),
        end=datetime(2026, 12, 1, 9, 35, tzinfo=tz),
    )
    assert ev.compute_slot_key("GRP_A") != ev.compute_slot_key("GRP_B")
