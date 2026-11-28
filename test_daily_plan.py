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
assert [field["name"] for field in embeds[0]["fields"]] == ["GODZINA", "PRZEDMIOT / TYP", "SALA"]
assert "08:00–09:35" in embeds[0]["fields"][0]["value"]
assert "Teoria grafów i sieci" in embeds[0]["fields"][1]["value"]

empty = module.build_daily_embeds(profile, [], date(2026, 11, 28), "Europe/Warsaw")
assert "Dzisiaj masz wolne" in empty[0]["description"]

# Winter/summer schedule checks: delivery window is local 05:00-06:59.
winter_6 = datetime(2026, 11, 27, 6, 5, tzinfo=tz)
summer_6 = datetime(2026, 7, 1, 6, 5, tzinfo=tz)
winter_7 = datetime(2026, 11, 27, 7, 5, tzinfo=tz)
assert 5 <= module._as_local_datetime(winter_6, "Europe/Warsaw").hour < 7
assert 5 <= module._as_local_datetime(summer_6, "Europe/Warsaw").hour < 7
assert not (5 <= module._as_local_datetime(winter_7, "Europe/Warsaw").hour < 7)

print("PASS: daily event filtering, sorting, 3-column embed, empty-day message, and timezone handling")
