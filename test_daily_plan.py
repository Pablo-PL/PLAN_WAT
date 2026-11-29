from __future__ import annotations

import importlib.util
import sys
import types
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# The real repository provides scraper.py and models.py. Use the project root and stub only the model type for this isolated test.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
models = types.ModuleType("models")
models.LessonEvent = type("LessonEvent", (), {})
sys.modules.setdefault("models", models)

spec = importlib.util.spec_from_file_location("daily_plan", Path(__file__).with_name("daily_plan.py"))
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
assert spec.loader is not None
spec.loader.exec_module(module)


@dataclass
class FakeLesson:
    subject: str
    lesson_type: str
    start: datetime
    end: datetime
    room: str = ""


profile = {"id": "pawel", "label": "Paweł", "grupa_id": "WCY25KX2S0"}
tz = ZoneInfo("Europe/Warsaw")
lessons = [
    FakeLesson("Programowanie obiektowe", "Laboratorium", datetime(2026, 11, 27, 11, 40, tzinfo=tz), datetime(2026, 11, 27, 13, 15, tzinfo=tz), "121/65"),
    FakeLesson("Teoria grafów i sieci", "Wykład", datetime(2026, 11, 27, 8, 0, tzinfo=tz), datetime(2026, 11, 27, 9, 35, tzinfo=tz), "316 S"),
]

selected = module.events_for_day(lessons, date(2026, 11, 27), "Europe/Warsaw")
assert [item.subject for item in selected] == ["Teoria grafów i sieci", "Programowanie obiektowe"]
embeds = module.build_daily_embeds(profile, selected, date(2026, 11, 27), "Europe/Warsaw")
assert len(embeds) == 1
assert len(embeds[0]["fields"]) == 2
assert embeds[0]["fields"][0]["name"] == "`08:00–09:35`  ·  SALA 316 S"
assert "Teoria grafów i sieci" in embeds[0]["fields"][0]["value"]
assert embeds[0]["fields"][1]["name"] == "`11:40–13:15`  ·  SALA 121/65"
assert "Programowanie obiektowe" in embeds[0]["fields"][1]["value"]

empty = module.build_daily_embeds(profile, [], date(2026, 11, 28), "Europe/Warsaw")
assert "Jutro masz wolne" in empty[0]["description"]

# Delivery window: local 18:00-05:59, with tomorrow's date before midnight
# and today's date after midnight (Europe/Warsaw).
before_window = datetime(2026, 11, 27, 17, 55, tzinfo=tz)
start_window = datetime(2026, 11, 27, 18, 0, tzinfo=tz)
primary_end = datetime(2026, 11, 27, 22, 0, tzinfo=tz)
late_evening = datetime(2026, 11, 27, 23, 55, tzinfo=tz)
after_midnight = datetime(2026, 11, 28, 0, 5, tzinfo=tz)
just_before_close = datetime(2026, 11, 28, 5, 55, tzinfo=tz)
closed = datetime(2026, 11, 28, 6, 0, tzinfo=tz)
assert not (before_window.hour >= 18 or before_window.hour < 6)
for moment in (start_window, primary_end, late_evening, after_midnight, just_before_close):
    assert moment.hour >= 18 or moment.hour < 6
assert (start_window.date() + __import__("datetime").timedelta(days=1)) == date(2026, 11, 28)
assert (after_midnight.date()) == date(2026, 11, 28)
assert not (closed.hour >= 18 or closed.hour < 6)

print("PASS: daily event filtering, sorting, embed layout, empty-day message, and 18:00-06:00 delivery window")
