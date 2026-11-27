from __future__ import annotations

import importlib.util
import sys
import types
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass
class LessonEvent:
    subject: str
    lesson_type: str
    start: datetime
    end: datetime
    room: str
    teacher: str
    raw_id: str

models = types.ModuleType("models")
models.LessonEvent = LessonEvent
sys.modules["models"] = models

spec = importlib.util.spec_from_file_location("scraper_planwat", Path(__file__).with_name("scraper.py"))
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

sample = r"""BEGIN:VCALENDAR
VERSION:2.0
X-PLAN-GROUP:WCY25KX2S0
X-PLAN-TERM:semestr zimowy 2026/27
X-PLAN-SEMESTER-START:20260921
X-PLAN-SEMESTER-END:20270215
X-PLAN-GENERATED:20261126
BEGIN:VEVENT
UID:20261005T0800-test@planwat
DTSTART;TZID=Europe/Warsaw:20261005T080000
DTEND;TZID=Europe/Warsaw:20261005T093500
SUMMARY:Teoria grafów i sieci
CATEGORIES:Wykład
LOCATION:316 S
END:VEVENT
BEGIN:VEVENT
UID:20261005T0950-test@planwat
DTSTART;TZID=Europe/Warsaw:20261005T095000
DTEND;TZID=Europe/Warsaw:20261005T112500
SUMMARY:Programowanie niskopoziomowe\,\nanaliza kodu
CATEGORIES:Laboratorium
LOCATION:Lab 12
END:VEVENT
BEGIN:VEVENT
UID:20261005T1140-test@planwat
DTSTART;TZID=Europe/Warsaw:20261005T114000
DTEND;TZID=Europe/Warsaw:20261005T131500
SUMMARY:XWychowanie fizyczne
CATEGORIES:Ćwiczenia
END:VEVENT
BEGIN:VEVENT
UID:20261005T1940-test@planwat
DTSTART;TZID=Europe/Warsaw:20261005T194000
DTEND;TZID=Europe/Warsaw:20261005T211500
SUMMARY:-
CATEGORIES:Studium Szkol. Wojs.
END:VEVENT
BEGIN:VEVENT
UID:20261006T0800-test@planwat
DTSTART;TZID=Europe/Warsaw:20261006T080000
DTEND;TZID=Europe/Warsaw:20261006T093500
SUMMARY:Cancelled lesson
CATEGORIES:Wykład
STATUS:CANCELLED
END:VEVENT
END:VCALENDAR
"""

events, meta = module.parse_planwat_ics(sample, "WCY25KX2S0")
assert meta["X-PLAN-GENERATED"] == "20261126"
assert len(events) == 2, [e.subject for e in events]
assert events[0].subject == "Teoria grafów i sieci"
assert events[0].room == "316 S"
assert events[0].teacher == ""
assert events[0].start.isoformat() == "2026-10-05T08:00:00+02:00"
assert events[0].raw_id == "WCY25KX2S0|2026_10_05|block1|0"
assert events[1].subject == "Programowanie niskopoziomowe,\nanaliza kodu"
assert events[1].raw_id == "WCY25KX2S0|2026_10_05|block2|1"
print("PASS: PlanWAT ICS parsing, timezone, escaped text, event filtering, and legacy IDs")
