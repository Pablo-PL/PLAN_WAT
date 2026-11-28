from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from events_bot import (
    EventService, OWN_MARKER, load_state, make_calendar_body,
    parse_command, parse_event_fields, reminder_candidates, save_state,
)


class FakeCalendar:
    def __init__(self):
        self.events = {}
        self.counter = 0

    def insert_event(self, calendar_id, body):
        self.counter += 1
        event = {"id": str(self.counter), **body}
        self.events[event["id"]] = event
        return event

    def list_events(self, calendar_id, time_min=None, time_max=None):
        return list(self.events.values())

    def patch_event(self, calendar_id, event_id, body):
        self.events[event_id].update(body)
        return self.events[event_id]

    def delete_event(self, calendar_id, event_id):
        self.events.pop(event_id)


def test_parse_commands():
    assert parse_command("dodaj / Egzamin / Matematyka / 3 / 15.12.2026").action == "dodaj"
    assert parse_command("usuń / Egzamin").fields == ("Egzamin",)
    assert parse_command("zmień / A / B / Fizyka / 2 / 16.12.2026").action == "zmień"
    with pytest.raises(ValueError):
        parse_command("dodaj / za mało")


def test_block_times():
    start, end = parse_event_fields("Egzamin", "Matematyka", "3", "15.12.2026")
    assert start.strftime("%H:%M") == "11:40"
    assert end.strftime("%H:%M") == "13:15"
    assert str(start.tzinfo) == "Europe/Warsaw"


@pytest.mark.parametrize("block,date_text", [("8", "15.12.2026"), ("0", "15.12.2026"), ("3", "31.02.2026"), ("3", "2026-12-15")])
def test_invalid_event_fields(block, date_text):
    with pytest.raises(ValueError):
        parse_event_fields("Egzamin", "Matematyka", block, date_text)


def test_crud_only_owned_events(tmp_path):
    calendar = FakeCalendar()
    state_path = tmp_path / "discord_events.json"
    service = EventService(calendar, "calendar", state_path)
    service.add("Egzamin", "Matematyka", "3", "15.12.2026")
    event = next(iter(calendar.events.values()))
    assert event["extendedProperties"]["private"]["kx2_owner"] == OWN_MARKER
    service.update("Egzamin", "Kolokwium", "Matematyka", "2", "16.12.2026")
    assert service.list_events()[0]["name"] == "Kolokwium"
    service.delete("Kolokwium")
    assert service.list_events() == []
    assert calendar.events == {}


def test_state_atomic_roundtrip(tmp_path):
    path = tmp_path / "state.json"
    state = {"events": {}, "sent_reminders": []}
    save_state(state, path)
    assert load_state(path) == state


def test_reminders_are_due_once_by_key():
    state = {
        "events": {"evt": {"name": "Egzamin", "subject": "Mat", "start": "2026-12-05T11:40:00+01:00"}},
        "sent_reminders": [],
    }
    now = datetime(2026, 11, 28, 8, 0, tzinfo=ZoneInfo("Europe/Warsaw"))
    due = reminder_candidates(state, now)
    assert len(due) == 1 and due[0][1] == 7
    state["sent_reminders"].append(due[0][0])
    assert reminder_candidates(state, now) == []
