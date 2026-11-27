from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests

from models import LessonEvent

WAT_BASE_URL = "https://planzajec.wcy.wat.edu.pl/pl/rozklad"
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


def fetch_schedule(
    grupa_id: str,
    mode: str | None = None,
    fixture_path: str | Path | None = None,
    timezone_name: str = DEFAULT_TIMEZONE,
    timeout_seconds: int = 20,
) -> list[LessonEvent]:
    """Fetch and normalize timetable events for a given WAT group ID.

    Modes:
      - "live"    : HTTP GET from planzajec.wcy.wat.edu.pl, parse HTML.
      - "fixture" : Load from JSON fixture file.
      - "mock"    : Return built-in sample events (no network needed).
    """
    resolved_mode = (mode or os.getenv("SCRAPER_MODE", "live")).strip().lower()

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
    # Keep the headers browser-like, but let Requests negotiate compression.
    # In particular, do not advertise "br" unless a Brotli decoder is installed.
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Upgrade-Insecure-Requests": "1",
    }

    session = requests.Session()
    session.headers.update(headers)

    try:
        # Try to initialize a browser-like session and collect cookies.
        # Some hosting providers (including CI runners) may receive 403 here.
        # A blocked landing page must not prevent trying the actual timetable URL.
        referer = "https://planzajec.wcy.wat.edu.pl/"
        try:
            landing_response = session.get(
                referer,
                timeout=timeout_seconds,
                allow_redirects=True,
            )
            if landing_response.ok:
                referer = landing_response.url
        except requests.RequestException:
            # Continue with a direct timetable request; it may be accessible
            # even when the site's landing page is not.
            pass

        response = session.get(
            url,
            headers={
                "Referer": referer,
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-User": "?1",
            },
            timeout=timeout_seconds,
            allow_redirects=True,
        )

        if response.status_code == 403:
            raise ScraperError(
                "WAT returned HTTP 403 for the timetable request. "
                "The GitHub Actions runner may be blocked by the server's "
                "firewall/WAF or IP policy; changing browser headers alone "
                "cannot reliably resolve an IP-based block."
            )

        response.raise_for_status()

        if not response.text.strip():
            raise ScraperError(
                f"The timetable endpoint returned an empty response: {response.url}"
            )

    except requests.RequestException as exc:
        raise ScraperError(f"Failed to fetch timetable from {url}: {exc}") from exc

    events = parse_wat_html(
        response.text,
        grupa_id=grupa_id,
        timezone_name=timezone_name,
    )
    if not events:
        raise ScraperError(
            "The WAT server responded, but no timetable entries were parsed. "
            "The page may have returned a bot-check, login page, or changed HTML."
        )

    return events
