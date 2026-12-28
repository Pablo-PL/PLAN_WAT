from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import time
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests

from models import LessonEvent

WAT_BASE_URL = "https://planzajec.wcy.wat.edu.pl/pl/rozklad"
PLANWAT_RAW_BASE = "https://raw.githubusercontent.com/kilerdevs/PlanWAT/data/timetables"
PLANWAT_FETCH_MAX_RETRIES = 3
PLANWAT_RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
DEFAULT_TIMEZONE = "Europe/Warsaw"
DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

# WAT "block" number → (start_time, end_time) as HH:MM strings
# Extracted from rozklad_container header on the live page
BLOCK_TIMES: dict[str, tuple[str, str]] = {
    "block1": ("08:00", "09:35"),
    "block2": ("09:50", "11:25"),
    "block3": ("11:40", "13:15"),
    "block4": ("13:30", "15:05"),
    "block5": ("16:00", "17:35"),
    "block6": ("17:50", "19:25"),
    "block7": ("19:40", "21:15"),
}

# Lesson type expansions seen in WAT HTML  (lowercase abbreviation → Polish name)
LESSON_TYPE_MAP = {
    "w":    "Wykład",
    "ć":    "Ćwiczenia",
    "c":    "Ćwiczenia",
    "l":    "Laboratorium",
    "p":    "Projekt",
    "s":    "Seminarium",
    "e":    "Egzamin",
    "inne": "Inne",
}

# Lesson entries to silently skip — abbreviations starting with these prefixes
# or full subject names matching these patterns are placeholder/irrelevant entries.
SKIP_ABBR_PREFIXES = ("x", "X")          # XWF, XWychowanie fizyczne – anulowane/placeholder
SKIP_SUBJECT_NAMES = {"-", "", "–"}       # S.Sz.W. entries have subject name "-"
SKIP_TYPE_NAMES    = {"s.sz.w.", "studium szkol. wojs."}  # military schedule block


class ScraperError(RuntimeError):
    """Raised when fetching or parsing the university timetable fails."""


def _get_tz(timezone_name: str = DEFAULT_TIMEZONE) -> ZoneInfo:
    return ZoneInfo(timezone_name)


def _parse_iso_datetime(value: str, timezone_name: str = DEFAULT_TIMEZONE) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_get_tz(timezone_name))
    return dt.astimezone(_get_tz(timezone_name))


def normalize_lesson_type(raw_type: str) -> str:
    """Normalize WAT lesson type abbreviation to a human-readable Polish name."""
    cleaned = raw_type.strip().rstrip(".")
    if not cleaned:
        return "Zajęcia"
    lowered = cleaned.lower()
    return LESSON_TYPE_MAP.get(lowered, cleaned.capitalize())


# ---------------------------------------------------------------------------
# WAT-specific HTML parser
# ---------------------------------------------------------------------------

# Lesson text format (from the hidden .lessons div):
#   DATE BLOCK ABBR (TYPE_ABBR) ROOM TEACHER_SHORT[GRP_NUM] FULL_NAME - (TYPE_FULL) - TEACHER_FULL #COLOR TEACHER_SHORT2
# Example:
#   2026_03_02 block2 Tpi (w) 314 S Wor.K.[1] Teoretyczne podstawy informatyki - (Wykład) - Worwa Kazimierz #CD5C5C Wor.K.
#
# We parse: date + block → start/end times; extract full name and type from the "- (Type) -" section.
_LESSON_RE = re.compile(
    r"^(?P<date>\d{4}_\d{2}_\d{2})\s+"       # e.g. 2026_03_02
    r"(?P<block>block\d)\s+"                   # e.g. block2
    r"(?P<abbr>\S+)\s+"                        # e.g. Tpi
    r"\((?P<type_abbr>[^)]+)\)\s+"             # e.g. (w)
    r"(?P<room_etc>.*?)"                        # everything before the [GRP_NUM] marker
    r"\[\d+\]\s+"                              # [1] group number
    r"(?P<full_name>.+?)\s+-\s+"               # full subject name
    r"\((?P<type_full>[^)]+)\)\s+-\s*"         # (Wykład) -
    r"(?P<teacher>.*?)\s+"                     # teacher name (may be empty)
    r"#[0-9A-Fa-f]{6}"                        # hex color – marks end of teacher
    r".*$",                                    # remainder (short teacher code, ignored)
    re.DOTALL,
)


def _parse_lesson_text(text: str) -> dict[str, str] | None:
    """Parse a single .lesson div's text into field dict, or None if unrecognised."""
    text = " ".join(text.split())  # collapse whitespace
    m = _LESSON_RE.match(text)
    if not m:
        return None
    return m.groupdict()


def _should_skip(event: LessonEvent) -> bool:
    """Return True for placeholder or irrelevant timetable entries."""
    name = event.subject.strip()
    # Skip entries with no meaningful subject name
    if name in SKIP_SUBJECT_NAMES:
        return True
    # Skip entries whose subject starts with X (cancelled / placeholder)
    if name.startswith(("X", "x")):
        return True
    # Skip military schedule blocks
    if event.lesson_type.lower() in SKIP_TYPE_NAMES:
        return True
    return False


def _build_lesson_event(
    fields: dict[str, str],
    grupa_id: str,
    idx: int,
    timezone_name: str,
) -> LessonEvent | None:
    date_str = fields["date"]          # 2026_03_02
    block    = fields["block"]         # block2
    full_name = fields["full_name"].strip()
    type_full = fields["type_full"].strip()
    room_etc  = fields["room_etc"].strip()
    teacher   = fields["teacher"].strip()

    if block not in BLOCK_TIMES:
        return None

    start_hm, end_hm = BLOCK_TIMES[block]
    date_parts = date_str.split("_")  # ['2026', '03', '02']
    if len(date_parts) != 3:
        return None

    tz = _get_tz(timezone_name)
    date_obj = datetime(int(date_parts[0]), int(date_parts[1]), int(date_parts[2]))

    def _parse_hm(hm: str) -> datetime:
        h, m = map(int, hm.split(":"))
        return date_obj.replace(hour=h, minute=m, tzinfo=tz)

    start_dt = _parse_hm(start_hm)
    end_dt   = _parse_hm(end_hm)

    # Room: room_etc contains "314 S" or "223 S" or "241 K, 240 K, -" etc.
    # Strip trailing teacher-short and separators; take first meaningful token(s)
    room = room_etc.rstrip(" -,").strip()

    lesson_type = normalize_lesson_type(type_full) if type_full else normalize_lesson_type(fields.get("type_abbr", ""))

    return LessonEvent(
        subject=full_name,
        lesson_type=lesson_type,
        start=start_dt,
        end=end_dt,
        room=room,
        teacher=teacher,
        raw_id=f"{grupa_id}|{date_str}|{block}|{idx}",
    )


def parse_wat_html(
    html: str,
    grupa_id: str,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> list[LessonEvent]:
    """Parse WAT WCY timetable HTML into normalized LessonEvent objects.

    The page stores all lesson data in hidden <div class="lessons"> elements,
    each containing multiple <div class="lesson"> children.  Each child's text
    encodes date, block number, subject, type, room, teacher, and colour.
    """
    soup = BeautifulSoup(html, "html.parser")

    lesson_divs = soup.find_all("div", class_="lesson")
    if not lesson_divs:
        return []

    events: list[LessonEvent] = []
    for idx, div in enumerate(lesson_divs):
        raw_text = div.get_text(" ", strip=True)
        fields = _parse_lesson_text(raw_text)
        if not fields:
            # Fallback: try to extract at minimum date + block + full name
            _fallback = _try_fallback_parse(raw_text, grupa_id, idx, timezone_name)
            if _fallback and not _should_skip(_fallback):
                events.append(_fallback)
            continue

        event = _build_lesson_event(fields, grupa_id, idx, timezone_name)
        if event and not _should_skip(event):
            events.append(event)

    return events


def _try_fallback_parse(
    text: str,
    grupa_id: str,
    idx: int,
    timezone_name: str,
) -> LessonEvent | None:
    """Best-effort parse when the main regex doesn't match (e.g. no teacher, special entries)."""
    # At minimum we need date + block
    date_m = re.search(r"(\d{4}_\d{2}_\d{2})", text)
    block_m = re.search(r"(block\d)", text)
    if not date_m or not block_m:
        return None

    date_str = date_m.group(1)
    block    = block_m.group(1)
    if block not in BLOCK_TIMES:
        return None

    # Try to find full subject name between [N] and - (Type) -
    name_m = re.search(r"\[\d+\]\s+(.+?)\s+-\s+\(([^)]+)\)", text)
    if not name_m:
        return None

    full_name = name_m.group(1).strip()
    type_full = name_m.group(2).strip()

    date_parts = date_str.split("_")
    tz = _get_tz(timezone_name)
    date_obj = datetime(int(date_parts[0]), int(date_parts[1]), int(date_parts[2]))
    start_hm, end_hm = BLOCK_TIMES[block]
    h, m = map(int, start_hm.split(":"))
    start_dt = date_obj.replace(hour=h, minute=m, tzinfo=tz)
    h, m = map(int, end_hm.split(":"))
    end_dt   = date_obj.replace(hour=h, minute=m, tzinfo=tz)

    return LessonEvent(
        subject=full_name,
        lesson_type=normalize_lesson_type(type_full),
        start=start_dt,
        end=end_dt,
        room="",
        teacher="",
        raw_id=f"{grupa_id}|{date_str}|{block}|fb|{idx}",
    )


# ---------------------------------------------------------------------------
# Fixture / mock loading (unchanged)
# ---------------------------------------------------------------------------

def load_events_from_fixture(
    fixture_path: Path,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> list[LessonEvent]:
    """Load normalized LessonEvent objects from a JSON fixture file."""
    if not fixture_path.exists():
        raise ScraperError(f"Fixture file not found: {fixture_path}")

    raw_data = json.loads(fixture_path.read_text(encoding="utf-8"))
    items: list[dict[str, Any]] = raw_data.get("events", raw_data) if isinstance(raw_data, dict) else raw_data

    events: list[LessonEvent] = []
    for idx, item in enumerate(items):
        events.append(
            LessonEvent(
                subject=str(item["subject"]).strip(),
                lesson_type=normalize_lesson_type(str(item.get("lesson_type", "Zajęcia"))),
                start=_parse_iso_datetime(str(item["start"]), timezone_name),
                end=_parse_iso_datetime(str(item["end"]), timezone_name),
                room=str(item.get("room", "")).strip(),
                teacher=str(item.get("teacher", "")).strip(),
                raw_id=str(item.get("raw_id") or f"fixture-{idx}"),
            )
        )
    return events


def get_mock_events(
    grupa_id: str,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> list[LessonEvent]:
    """Return deterministic mock events for testing sync logic offline."""
    tz = _get_tz(timezone_name)
    base_monday = datetime(2026, 11, 30, 8, 0, tzinfo=tz)
    return [
        LessonEvent(
            subject="Matematyka dyskretna",
            lesson_type="Wykład",
            start=base_monday,
            end=base_monday + timedelta(minutes=95),
            room="134/65",
            teacher="dr hab. Jan Kowalski",
            raw_id=f"{grupa_id}-mock-1",
        ),
        LessonEvent(
            subject="Matematyka dyskretna",
            lesson_type="Ćwiczenia",
            start=base_monday + timedelta(days=1, hours=2),
            end=base_monday + timedelta(days=1, hours=3, minutes=35),
            room="205/65",
            teacher="mgr Anna Nowak",
            raw_id=f"{grupa_id}-mock-2",
        ),
        LessonEvent(
            subject="Programowanie obiektowe",
            lesson_type="Laboratorium",
            start=base_monday + timedelta(days=2, hours=4),
            end=base_monday + timedelta(days=2, hours=5, minutes=35),
            room="lab. 12/65",
            teacher="dr inż. Piotr Wiśniewski",
            raw_id=f"{grupa_id}-mock-3",
        ),
    ]



# ---------------------------------------------------------------------------
# PlanWAT iCalendar source (cloud-friendly alternative to the WAT HTML source)
# ---------------------------------------------------------------------------

def _unfold_ical_lines(content: str) -> list[str]:
    """Unfold RFC 5545 continuation lines."""
    physical = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    logical: list[str] = []
    for line in physical:
        if line.startswith((" ", "\t")) and logical:
            logical[-1] += line[1:]
        elif line:
            logical.append(line)
    return logical


def _ical_unescape(value: str) -> str:
    """Unescape the text value encoding used by iCalendar."""
    return (
        value.replace("\\N", "\n")
        .replace("\\n", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
    ).strip()


def _ical_property(line: str) -> tuple[str, dict[str, str], str] | None:
    """Split an iCalendar content line into name, parameters and value."""
    if ":" not in line:
        return None
    left, value = line.split(":", 1)
    parts = left.split(";")
    name = parts[0].upper()
    params: dict[str, str] = {}
    for item in parts[1:]:
        if "=" in item:
            key, val = item.split("=", 1)
            params[key.upper()] = val.strip('"')
    return name, params, value


def _ical_datetime(
    value: str,
    params: dict[str, str],
    timezone_name: str,
) -> datetime | None:
    """Parse a DATE-TIME property into the configured local timezone.

    DATE-only values are all-day events and are intentionally ignored by this
    timetable synchronizer.
    """
    value = value.strip()
    if len(value) == 8 and value.isdigit():
        return None

    if value.endswith("Z"):
        parsed = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        return parsed.astimezone(ZoneInfo(timezone_name))

    fmt = "%Y%m%dT%H%M%S" if len(value) >= 15 else "%Y%m%dT%H%M"
    parsed = datetime.strptime(value, fmt)
    tzid = params.get("TZID") or timezone_name
    return parsed.replace(tzinfo=ZoneInfo(tzid)).astimezone(ZoneInfo(timezone_name))


def _planwat_block_for_start(start: datetime) -> str | None:
    start_hm = start.strftime("%H:%M")
    for block, (block_start, _block_end) in BLOCK_TIMES.items():
        if start_hm == block_start:
            return block
    return None


def parse_planwat_ics(
    content: str,
    grupa_id: str,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> tuple[list[LessonEvent], dict[str, str]]:
    """Parse PlanWAT's published .ics calendar into normalized LessonEvent objects.

    Returns (events, calendar_metadata). The PlanWAT feed intentionally does
    not contain lecturer names, so LessonEvent.teacher is left empty.
    """
    lines = _unfold_ical_lines(content)
    if "BEGIN:VCALENDAR" not in lines or "END:VCALENDAR" not in lines:
        raise ScraperError("PlanWAT returned an invalid iCalendar document (missing VCALENDAR markers).")

    metadata: dict[str, str] = {}
    raw_events: list[dict[str, tuple[dict[str, str], str]]] = []
    current: dict[str, tuple[dict[str, str], str]] | None = None

    for line in lines:
        if line == "BEGIN:VEVENT":
            if current is not None:
                raise ScraperError("PlanWAT calendar contains a nested VEVENT.")
            current = {}
            continue
        if line == "END:VEVENT":
            if current is None:
                raise ScraperError("PlanWAT calendar contains END:VEVENT without BEGIN:VEVENT.")
            raw_events.append(current)
            current = None
            continue

        prop = _ical_property(line)
        if not prop:
            continue
        name, params, value = prop
        if current is None:
            if name.startswith("X-PLAN-"):
                metadata[name] = value.strip()
        else:
            current[name] = (params, value)

    if current is not None:
        raise ScraperError("PlanWAT calendar ended before VEVENT was closed.")

    calendar_group = metadata.get("X-PLAN-GROUP", "").strip()
    if not calendar_group:
        raise ScraperError("PlanWAT calendar is missing X-PLAN-GROUP metadata.")
    if calendar_group.upper() != grupa_id.upper():
        raise ScraperError(
            f"PlanWAT returned calendar for {calendar_group}, expected {grupa_id}."
        )

    events: list[LessonEvent] = []
    seen_uids: set[str] = set()
    for idx, props in enumerate(raw_events):
        status = props.get("STATUS", ({}, ""))[1].strip().upper()
        if status == "CANCELLED":
            continue

        start_prop = props.get("DTSTART")
        end_prop = props.get("DTEND")
        if not start_prop or not end_prop:
            continue

        start = _ical_datetime(start_prop[1], start_prop[0], timezone_name)
        end = _ical_datetime(end_prop[1], end_prop[0], timezone_name)
        if start is None or end is None:
            continue
        if end <= start:
            continue

        summary = _ical_unescape(props.get("SUMMARY", ({}, ""))[1])
        category = _ical_unescape(props.get("CATEGORIES", ({}, ""))[1])
        location = _ical_unescape(props.get("LOCATION", ({}, ""))[1])
        uid = _ical_unescape(props.get("UID", ({}, ""))[1])
        if not summary:
            continue
        if uid:
            if uid in seen_uids:
                raise ScraperError(f"Duplicate UID in PlanWAT calendar: {uid}")
            seen_uids.add(uid)

        # Preserve the legacy identity layout used by the WAT HTML scraper:
        # group|YYYY_MM_DD|block|index. Index counts all VEVENTs, including
        # skipped entries, which keeps existing state matching as close as possible.
        block = _planwat_block_for_start(start)
        date_key = start.strftime("%Y_%m_%d")
        event_key = block or (uid if uid else f"event{idx}")

        event = LessonEvent(
            subject=summary,
            lesson_type=normalize_lesson_type(category or "Zajęcia"),
            start=start,
            end=end,
            room=location,
            teacher="",
            raw_id=f"{grupa_id}|{date_key}|{event_key}|{idx}",
        )
        if not _should_skip(event):
            events.append(event)

    if not events:
        raise ScraperError(
            f"PlanWAT calendar for {grupa_id} contained no usable timetable events; refusing empty sync."
        )

    events.sort(key=lambda event: (event.start, event.end, event.subject))
    return events, metadata


def _planwat_semester_candidates(today: date, forced_term: str | None) -> list[str]:
    """Build semester folder names used by PlanWAT's data branch."""
    if forced_term:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", forced_term):
            raise ScraperError("Invalid PLANWAT_TERM; use a semester folder such as 2026-27-zima.")
        return [forced_term]

    # Academic year starts in August. We fetch both terms for that year and
    # select the calendar whose published semester date range contains today.
    academic_start = today.year if today.month >= 8 else today.year - 1
    academic_end = str(academic_start + 1)[-2:]
    prefix = f"{academic_start}-{academic_end}-"
    return [f"{prefix}zima", f"{prefix}lato"]


def _planwat_retry_delay(response: requests.Response | None, attempt: int) -> float:
    if response is not None:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return min(max(float(retry_after), 0.5), 30.0)
            except ValueError:
                pass
    return min(float(2 ** attempt), 15.0)


def _get_planwat_with_retries(
    session: requests.Session,
    url: str,
    timeout_seconds: int,
    max_retries: int = PLANWAT_FETCH_MAX_RETRIES,
) -> requests.Response:
    """Fetch a PlanWAT URL with bounded retries on transient HTTP/network errors."""
    last_exc: requests.RequestException | None = None
    last_response: requests.Response | None = None
    for attempt in range(max_retries + 1):
        try:
            response = session.get(url, timeout=timeout_seconds)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt >= max_retries:
                raise ScraperError(f"Failed to fetch PlanWAT calendar from {url}: {exc}") from exc
            delay = _planwat_retry_delay(None, attempt)
            print(
                f"[WARN] PlanWAT request error ({type(exc).__name__}) for {url}; "
                f"retrying in {delay:.1f}s (attempt {attempt + 1}/{max_retries + 1})."
            )
            time.sleep(delay)
            continue

        last_response = response
        if response.status_code in PLANWAT_RETRY_STATUS_CODES and attempt < max_retries:
            delay = _planwat_retry_delay(response, attempt)
            print(
                f"[WARN] PlanWAT returned HTTP {response.status_code} for {url}; "
                f"retrying in {delay:.1f}s (attempt {attempt + 1}/{max_retries + 1})."
            )
            time.sleep(delay)
            continue
        return response

    if last_exc is not None:
        raise ScraperError(f"Failed to fetch PlanWAT calendar from {url}: {last_exc}") from last_exc
    assert last_response is not None
    return last_response


def fetch_planwat_schedule(
    grupa_id: str,
    timezone_name: str = DEFAULT_TIMEZONE,
    timeout_seconds: int = 20,
) -> list[LessonEvent]:
    """Fetch current group calendar from PlanWAT's public data branch."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", grupa_id):
        raise ScraperError(f"Invalid WAT group ID: {grupa_id!r}")

    today = datetime.now(ZoneInfo(timezone_name)).date()
    forced_term = os.getenv("PLANWAT_TERM", "").strip() or None
    terms = _planwat_semester_candidates(today, forced_term)
    session = requests.Session()
    session.headers.update({
        "User-Agent": "WAT-Timetable-Sync/1.0 (+https://github.com/)",
        "Accept": "text/calendar,text/plain;q=0.9,*/*;q=0.8",
        "Cache-Control": "no-cache",
    })

    available: list[tuple[date | None, date | None, list[LessonEvent], dict[str, str], str]] = []
    not_found: list[str] = []
    for term in terms:
        url = f"{PLANWAT_RAW_BASE}/{term}/{grupa_id}.ics"
        response = _get_planwat_with_retries(session, url, timeout_seconds=timeout_seconds)

        if response.status_code == 404:
            not_found.append(term)
            continue
        if response.status_code != 200:
            raise ScraperError(
                f"PlanWAT returned HTTP {response.status_code} for {url}; refusing to sync uncertain data."
            )

        events, metadata = parse_planwat_ics(response.text, grupa_id, timezone_name)
        start_text = metadata.get("X-PLAN-SEMESTER-START", "")
        end_text = metadata.get("X-PLAN-SEMESTER-END", "")
        if not start_text or not end_text:
            raise ScraperError(
                f"PlanWAT calendar for {grupa_id} is missing semester date metadata."
            )
        try:
            semester_start = datetime.strptime(start_text, "%Y%m%d").date() if start_text else None
            semester_end = datetime.strptime(end_text, "%Y%m%d").date() if end_text else None
        except ValueError as exc:
            raise ScraperError(f"Invalid semester date metadata in PlanWAT calendar for {grupa_id}.") from exc
        available.append((semester_start, semester_end, events, metadata, term))

    if not available:
        terms_text = ", ".join(not_found or terms)
        raise ScraperError(
            f"PlanWAT has no calendar for group {grupa_id} in candidate semester folders: {terms_text}."
        )

    # Prefer the semester covering today's date. If neither calendar covers
    # today, choose the nearest upcoming term; otherwise the most recent past.
    covering = [item for item in available if item[0] and item[1] and item[0] <= today <= item[1]]
    if covering:
        chosen = covering[0]
    else:
        upcoming = [item for item in available if item[0] and item[0] > today]
        if upcoming:
            chosen = min(upcoming, key=lambda item: item[0])
        else:
            past = [item for item in available if item[1]]
            chosen = max(past, key=lambda item: item[1]) if past else available[0]

    _start, _end, events, metadata, term = chosen
    generated = metadata.get("X-PLAN-GENERATED", "unknown")
    print(
        f"PlanWAT: group={grupa_id}, term={term}, generated={generated}, events={len(events)}"
    )
    return events

def fetch_schedule(
    grupa_id: str,
    mode: str | None = None,
    fixture_path: str | Path | None = None,
    timezone_name: str = DEFAULT_TIMEZONE,
    timeout_seconds: int = 20,
) -> list[LessonEvent]:
    """Fetch and normalize timetable events for a given WAT group ID.

    Modes:
      - "planwat" : Fetch the group iCalendar feed from PlanWAT data branch (recommended).
      - "live"    : HTTP GET from planzajec.wcy.wat.edu.pl, parse HTML.
      - "fixture" : Load from JSON fixture file.
      - "mock"    : Return built-in sample events (no network needed).
    """
    resolved_mode = (mode or os.getenv("SCRAPER_MODE", "planwat")).strip().lower()

    if resolved_mode == "planwat":
        return fetch_planwat_schedule(grupa_id, timezone_name, timeout_seconds)

    if resolved_mode == "mock":
        return get_mock_events(grupa_id, timezone_name=timezone_name)

    if resolved_mode == "fixture":
        env_fixture = os.getenv("SCRAPER_FIXTURE_PATH")
        if fixture_path:
            path = Path(fixture_path)
        elif env_fixture:
            path = Path(env_fixture)
        else:
            group_fixture = DEFAULT_FIXTURES_DIR / f"{grupa_id}.json"
            path = group_fixture if group_fixture.exists() else DEFAULT_FIXTURES_DIR / "sample_schedule.json"
        return load_events_from_fixture(path, timezone_name=timezone_name)

    if resolved_mode != "live":
        raise ScraperError(f"Unsupported SCRAPER_MODE: {resolved_mode!r}")

    url = f"{WAT_BASE_URL}?grupa_id={grupa_id}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate, br",
        "Referer": "https://planzajec.wcy.wat.edu.pl/",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    }
    session = requests.Session()
    session.headers.update(headers)
    try:
        # First hit the main page to get cookies (session init)
        session.get("https://planzajec.wcy.wat.edu.pl/", timeout=timeout_seconds)
        response = session.get(url, timeout=timeout_seconds)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise ScraperError(f"Failed to fetch timetable from {url}: {exc}") from exc

    return parse_wat_html(response.text, grupa_id=grupa_id, timezone_name=timezone_name)
