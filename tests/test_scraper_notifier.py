from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from notifier import format_discord_embeds
from models import SyncChange


# ---------------------------------------------------------------------------
# Color-coded Discord embeds
# ---------------------------------------------------------------------------

def test_discord_embed_categories_and_fields():
    tz = timezone(timedelta(hours=1))
    embeds = format_discord_embeds("ignored label", "WCY25KX2S0", [
        SyncChange("added", "Matematyka", "Wykład", datetime(2026, 11, 30, 8, 0, tzinfo=tz), room="134", end=datetime(2026, 11, 30, 9, 35, tzinfo=tz)),
        SyncChange("updated", "Fizyka", "Laboratorium", datetime(2026, 12, 1, 10, 0, tzinfo=tz), room="202", details="sala 10 → 202", end=datetime(2026, 12, 1, 11, 35, tzinfo=tz)),
        SyncChange("removed", "Chemia", "Ćwiczenia", datetime(2026, 12, 2, 12, 0, tzinfo=tz), room="15", end=datetime(2026, 12, 2, 13, 35, tzinfo=tz)),
    ])
    assert len(embeds) == 3
    assert [e["color"] for e in embeds] == [0x00C853, 0xFF9800, 0xF44336]
    assert all(e["title"] == "WCY25KX2S0" for e in embeds)
    assert "DODANIE" in embeds[0]["description"]
    assert "ZMIANA SALI" in embeds[1]["description"]
    assert "USUNIĘCIE" in embeds[2]["description"]
    assert embeds[0]["fields"][0]["value"] == "poniedziałek, 30.11.2026"
    assert embeds[0]["fields"][1]["value"] == "08:00 – 09:35"
    assert embeds[1]["fields"][3]["value"] == "202"
    assert embeds[2]["fields"][3]["value"] == "15"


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



def test_discord_embed_shows_profile_and_full_update_details():
    tz = timezone(timedelta(hours=1))
    change = SyncChange(
        "updated",
        "Fizyka",
        "Laboratorium",
        datetime(2026, 12, 1, 10, 0, tzinfo=tz),
        room="202",
        details="sala 10 → 202, prowadzący dr A → dr B",
        end=datetime(2026, 12, 1, 11, 35, tzinfo=tz),
    )
    embed = format_discord_embeds("Paweł", "WCY25KX2S0", [change])[0]
    assert embed["title"] == "WCY25KX2S0"
    assert embed["author"]["name"] == "Paweł"
    details = next(field for field in embed["fields"] if field["name"] == "Co się zmieniło")
    assert "sala 10 → 202" in details["value"]
    assert "prowadzący dr A → dr B" in details["value"]


# ---------------------------------------------------------------------------
# Discord delivery confirmation and error handling
# ---------------------------------------------------------------------------

class _FakeResponse:
    def __init__(self, status_code: int, payload=None, headers: dict[str, str] | None = None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)


def test_send_discord_notification_uses_wait_true_and_logs_id(monkeypatch, capsys):
    import notifier

    calls = []

    class _FakeSession:
        def post(self, url, params=None, json=None, timeout=None):
            calls.append((url, params, json, timeout))
            return _FakeResponse(200, {"id": "1234567890"})

    monkeypatch.setattr(notifier.requests, "Session", _FakeSession)
    tz = timezone(timedelta(hours=1))
    change = SyncChange("added", "Matematyka", "Wykład", datetime(2026, 12, 1, 8, 0, tzinfo=tz))

    delivered = notifier.send_discord_notification(
        label="Paweł",
        grupa_id="WCY25KX2S0",
        changes=[change],
        webhook_url="https://discord.com/api/webhooks/1/token",
    )
    assert delivered is True
    assert len(calls) == 1
    assert calls[0][1] == {"wait": "true"}
    out = capsys.readouterr().out
    assert "id=1234567890" in out


def test_send_discord_notification_does_not_retry_permanent_4xx(monkeypatch):
    import notifier

    attempts = 0

    class _FakeSession:
        def post(self, url, params=None, json=None, timeout=None):
            nonlocal attempts
            attempts += 1
            return _FakeResponse(404, {"message": "Unknown Webhook"})

    monkeypatch.setattr(notifier.requests, "Session", _FakeSession)
    monkeypatch.setattr(notifier.time, "sleep", lambda _s: None)
    tz = timezone(timedelta(hours=1))
    change = SyncChange("added", "Matematyka", "Wykład", datetime(2026, 12, 1, 8, 0, tzinfo=tz))

    delivered = notifier.send_discord_notification(
        label="Paweł",
        grupa_id="WCY25KX2S0",
        changes=[change],
        webhook_url="https://discord.com/api/webhooks/1/token",
    )
    assert delivered is False
    assert attempts == 1


def test_send_discord_notification_retries_503_then_succeeds(monkeypatch):
    import notifier

    responses = [_FakeResponse(503), _FakeResponse(200, {"id": "999"})]

    class _FakeSession:
        def post(self, url, params=None, json=None, timeout=None):
            return responses.pop(0)

    monkeypatch.setattr(notifier.requests, "Session", _FakeSession)
    monkeypatch.setattr(notifier.time, "sleep", lambda _s: None)
    tz = timezone(timedelta(hours=1))
    change = SyncChange("added", "Matematyka", "Wykład", datetime(2026, 12, 1, 8, 0, tzinfo=tz))

    delivered = notifier.send_discord_notification(
        label="Paweł",
        grupa_id="WCY25KX2S0",
        changes=[change],
        webhook_url="https://discord.com/api/webhooks/1/token",
    )
    assert delivered is True
    assert responses == []


# ---------------------------------------------------------------------------
# PlanWAT fetch retry handling
# ---------------------------------------------------------------------------

def test_planwat_fetch_retries_503_and_succeeds(monkeypatch):
    import scraper

    responses = [_FakeResponse(503), _FakeResponse(503), _FakeResponse(200)]

    class _FakeSession:
        def get(self, url, timeout=None):
            return responses.pop(0)

    monkeypatch.setattr(scraper.time, "sleep", lambda _s: None)
    resp = scraper._get_planwat_with_retries(_FakeSession(), "https://example.test/a.ics", timeout_seconds=5)
    assert resp.status_code == 200
    assert responses == []


def test_planwat_fetch_does_not_retry_404(monkeypatch):
    import scraper

    attempts = 0

    class _FakeSession:
        def get(self, url, timeout=None):
            nonlocal attempts
            attempts += 1
            return _FakeResponse(404)

    monkeypatch.setattr(scraper.time, "sleep", lambda _s: None)
    resp = scraper._get_planwat_with_retries(_FakeSession(), "https://example.test/missing.ics", timeout_seconds=5)
    assert resp.status_code == 404
    assert attempts == 1


def test_planwat_fetch_raises_scraper_error_after_network_retries(monkeypatch):
    import requests
    import scraper

    attempts = 0

    class _FakeSession:
        def get(self, url, timeout=None):
            nonlocal attempts
            attempts += 1
            raise requests.ConnectionError("boom")

    monkeypatch.setattr(scraper.time, "sleep", lambda _s: None)
    with pytest.raises(scraper.ScraperError):
        scraper._get_planwat_with_retries(
            _FakeSession(),
            "https://example.test/a.ics",
            timeout_seconds=5,
            max_retries=2,
        )
    assert attempts == 3

