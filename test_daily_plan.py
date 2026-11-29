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

# Delivery window: local 14:00-05:59, including the overnight period.
winter_14 = datetime(2026, 11, 27, 14, 5, tzinfo=tz)
summer_15 = datetime(2026, 7, 1, 15, 5, tzinfo=tz)
late_night = datetime(2026, 11, 28, 2, 5, tzinfo=tz)
just_before_close = datetime(2026, 11, 28, 5, 55, tzinfo=tz)
closed = datetime(2026, 11, 28, 6, 5, tzinfo=tz)
assert module._as_local_datetime(winter_14, "Europe/Warsaw").hour >= 14
assert module._as_local_datetime(summer_15, "Europe/Warsaw").hour >= 14
assert module._as_local_datetime(late_night, "Europe/Warsaw").hour < 6
assert module._as_local_datetime(just_before_close, "Europe/Warsaw").hour < 6
assert not (module._as_local_datetime(closed, "Europe/Warsaw").hour >= 14 or module._as_local_datetime(closed, "Europe/Warsaw").hour < 6)

print("PASS: daily event filtering, sorting, mobile embed layout, empty-day message, and timezone handling")
