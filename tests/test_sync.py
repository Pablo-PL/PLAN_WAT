from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from gcal import DryRunCalendarClient
from models import LessonEvent, ProfileConfig, SyncChange
from notifier import format_discord_embeds
from state_manager import assign_subject_color, is_sync_due, load_state
import sync as sync_module
from sync import sync_profile


def _make_profile() -> ProfileConfig:
    return ProfileConfig(
        id="jan",
        label="Jan",
        grupa_id="WCY25KX2S0",
        calendar_id="cal-jan",
        interval_hours=4,
        enabled=True,
    )


def test_slot_key_stability_and_sensitivity():
    tz = timezone(timedelta(hours=1))
    base = LessonEvent(
        subject="Matematyka",
        lesson_type="Wykład",
        start=datetime(2026, 11, 30, 8, 0, tzinfo=tz),
        end=datetime(2026, 11, 30, 9, 35, tzinfo=tz),
        room="101",
        teacher="dr A",
    )
    changed_room = LessonEvent(
        subject="Matematyka",
        lesson_type="Wykład",
        start=datetime(2026, 11, 30, 8, 0, tzinfo=tz),
        end=datetime(2026, 11, 30, 9, 35, tzinfo=tz),
        room="202",
        teacher="dr B",
    )
    moved_time = LessonEvent(
        subject="Matematyka",
        lesson_type="Wykład",
        start=datetime(2026, 12, 1, 8, 0, tzinfo=tz),
        end=datetime(2026, 12, 1, 9, 35, tzinfo=tz),
        room="101",
        teacher="dr A",
    )

    assert base.compute_slot_key("WCY25KX2S0") == changed_room.compute_slot_key("WCY25KX2S0")
    assert base.compute_slot_key("WCY25KX2S0") != moved_time.compute_slot_key("WCY25KX2S0")
    assert base.compute_source_hash() != changed_room.compute_source_hash()


def test_subject_color_assignment_deterministic():
    state = {"subject_colors": {}}
    c1 = assign_subject_color(state, "Analiza")
    c2 = assign_subject_color(state, "Fizyka")
    assert c1 == "1"
    assert c2 == "2"
    assert assign_subject_color(state, "Analiza") == "1"


def test_interval_scheduling():
    now = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
    assert is_sync_due({}, interval_hours=4, now=now) is True
    assert is_sync_due({"last_successful_sync": (now - timedelta(hours=3)).isoformat()}, 4, now=now) is False
    assert is_sync_due({"last_successful_sync": (now - timedelta(hours=4)).isoformat()}, 4, now=now) is True


def test_sync_manual_delete_and_preserve_manual_edits(tmp_path: Path):
    profile = _make_profile()
    state_dir = tmp_path / "state"
    client = DryRunCalendarClient()

    # 1. Initial sync using mock schedule (3 events)
    res1 = sync_profile(
        profile=profile,
        calendar_client=client,
        scraper_mode="mock",
        state_dir=state_dir,
        force=True,
    )
    assert res1.added == 3
    assert len(client.list_events(profile.calendar_id)) == 3

    # 2. Simulate user manually deleting 1 event from Google Calendar
    gcal_events = client.list_events(profile.calendar_id)
    deleted_event = gcal_events[0]
    deleted_slot_key = deleted_event["extendedProperties"]["private"]["wat_slot_key"]
    client.delete_event(profile.calendar_id, deleted_event["id"])

    # Also simulate user manually editing summary/description of another event in GCal
    kept_event = gcal_events[1]
    client.patch_event(profile.calendar_id, kept_event["id"], {"summary": "Moja własna notatka"})

    # 3. Second sync: deleted slot must NOT be recreated; kept event must NOT be overwritten
    res2 = sync_profile(
        profile=profile,
        calendar_client=client,
        scraper_mode="mock",
        state_dir=state_dir,
        force=True,
    )
    assert res2.added == 0
    assert res2.updated == 0
    assert res2.ignored_deleted == 1
    assert res2.unchanged == 2

    state = load_state(profile.id, profile.grupa_id, state_dir=state_dir)
    assert deleted_slot_key in state["deleted_slots"]
    # User's manual edit is preserved
    refreshed = {e["id"]: e for e in client.list_events(profile.calendar_id)}
    assert refreshed[kept_event["id"]]["summary"] == "Moja własna notatka"


def test_sync_updates_only_when_source_hash_changes(tmp_path: Path):
    profile = _make_profile()
    state_dir = tmp_path / "state"
    fixture_path = tmp_path / "schedule.json"
    fixture_path.write_text(
        json.dumps(
            {
                "events": [
                    {
                        "subject": "Bazy danych",
                        "lesson_type": "Wykład",
                        "start": "2026-12-03T10:00:00+01:00",
                        "end": "2026-12-03T11:35:00+01:00",
                        "room": "100",
                        "teacher": "dr X",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    client = DryRunCalendarClient()

    res1 = sync_profile(
        profile=profile,
        calendar_client=client,
        scraper_mode="fixture",
        fixture_path=fixture_path,
        state_dir=state_dir,
        force=True,
    )
    assert res1.added == 1

    # Change room in source -> same slot_key, different source_hash -> patch_event triggered
    fixture_path.write_text(
        json.dumps(
            {
                "events": [
                    {
                        "subject": "Bazy danych",
                        "lesson_type": "Wykład",
                        "start": "2026-12-03T10:00:00+01:00",
                        "end": "2026-12-03T11:35:00+01:00",
                        "room": "250",
                        "teacher": "dr X",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    res2 = sync_profile(
        profile=profile,
        calendar_client=client,
        scraper_mode="fixture",
        fixture_path=fixture_path,
        state_dir=state_dir,
        force=True,
    )
    assert res2.updated == 1
    assert "sala 100 → 250" in res2.changes[0].details


def test_discord_embed_format():
    tz = timezone(timedelta(hours=1))
    embeds = format_discord_embeds(
        label="Jan",
        grupa_id="WCY25KX2S0",
        changes=[
            SyncChange("added", "Matematyka", "Wykład", datetime(2026, 11, 30, 8, 0, tzinfo=tz), room="134", end=datetime(2026, 11, 30, 9, 35, tzinfo=tz)),
            SyncChange("updated", "Fizyka", "Laboratorium", datetime(2026, 12, 1, 10, 0, tzinfo=tz), room="20", details="sala 10 → 20", end=datetime(2026, 12, 1, 11, 35, tzinfo=tz)),
            SyncChange("removed", "Chemia", "Ćwiczenia", datetime(2026, 12, 2, 12, 0, tzinfo=tz), room="15", end=datetime(2026, 12, 2, 13, 35, tzinfo=tz)),
        ],
    )
    assert len(embeds) == 3
    assert all(e["title"] == "WCY25KX2S0" for e in embeds)
    assert "DODANIE" in embeds[0]["description"]
    assert "MODYFIKACJA SALI" in embeds[1]["description"]
    assert "USUNIĘCIE" in embeds[2]["description"]
    assert [e["color"] for e in embeds] == [0x00C853, 0xFF9800, 0xF44336]



def test_failed_discord_notification_is_retried_from_state(tmp_path: Path, monkeypatch):
    profile = _make_profile()
    state_dir = tmp_path / "state"
    client = DryRunCalendarClient()
    calls = []

    def failed_delivery(**kwargs):
        calls.append(kwargs)
        return False

    monkeypatch.setattr(sync_module, "send_discord_notification", failed_delivery)
    first = sync_profile(
        profile=profile,
        calendar_client=client,
        scraper_mode="mock",
        state_dir=state_dir,
        force=True,
    )
    assert first.added == 3
    state = load_state(profile.id, profile.grupa_id, state_dir=state_dir)
    assert len(state["pending_notifications"]) == 1

    def successful_delivery(**kwargs):
        calls.append(kwargs)
        return True

    monkeypatch.setattr(sync_module, "send_discord_notification", successful_delivery)
    second = sync_profile(
        profile=profile,
        calendar_client=client,
        scraper_mode="mock",
        state_dir=state_dir,
        force=True,
    )
    assert second.unchanged == 3
    state = load_state(profile.id, profile.grupa_id, state_dir=state_dir)
    assert state["pending_notifications"] == []
    assert len(calls) == 2
