from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Iterable
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests

from scraper import fetch_schedule

DEFAULT_CONFIG = Path(__file__).resolve().parent / "config.json"
DISCORD_COLOR = 0x5865F2
DISCORD_FIELD_LIMIT = 1024
DISCORD_MAX_EMBEDS_PER_MESSAGE = 1  # keep each Discord message within embed limits
DEFAULT_SENT_STATE = Path(__file__).resolve().parent / "state" / "daily_plan_sent.json"

POLISH_DAYS = (
    "poniedziałek",
    "wtorek",
    "środa",
    "czwartek",
    "piątek",
    "sobota",
    "niedziela",
)


def _load_config(path: Path) -> tuple[str, list[dict[str, Any]]]:
    if not path.is_file():
        raise FileNotFoundError(f"Nie znaleziono konfiguracji: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Niepoprawny JSON w {path}: {exc}") from exc

    timezone_name = str(data.get("timezone") or "Europe/Warsaw")
    # Validate timezone before starting network requests.
    ZoneInfo(timezone_name)
    profiles = data.get("profiles")
    if not isinstance(profiles, list):
        raise ValueError("config.json musi zawierać tablicę 'profiles'.")
    return timezone_name, profiles


def _as_local_datetime(value: datetime, timezone_name: str) -> datetime:
    tz = ZoneInfo(timezone_name)
    if value.tzinfo is None:
        return value.replace(tzinfo=tz)
    return value.astimezone(tz)


def events_for_day(
    events: Iterable[Any],
    target_day: date,
    timezone_name: str,
) -> list[Any]:
    """Filter and sort lessons by their local start date."""
    selected = [
        event
        for event in events
        if _as_local_datetime(event.start, timezone_name).date() == target_day
    ]
    return sorted(
        selected,
        key=lambda event: (
            _as_local_datetime(event.start, timezone_name),
            _as_local_datetime(event.end, timezone_name),
            event.subject.casefold(),
        ),
    )


def _clean_cell(value: str, fallback: str = "—") -> str:
    cleaned = " ".join(str(value or "").split())
    return cleaned or fallback


def _row_values(lesson: Any, timezone_name: str) -> tuple[str, str, str]:
    start = _as_local_datetime(lesson.start, timezone_name)
    end = _as_local_datetime(lesson.end, timezone_name)
    time_value = f"`{start:%H:%M}–{end:%H:%M}`"
    subject = _clean_cell(lesson.subject)
    lesson_type = _clean_cell(getattr(lesson, "lesson_type", "Zajęcia"), "Zajęcia")
    subject_value = f"**{subject}** · {lesson_type}"
    room_value = _clean_cell(getattr(lesson, "room", ""))
    return time_value, subject_value, room_value


def _split_rows_for_discord(lessons: list[Any], timezone_name: str) -> list[list[tuple[str, str, str]]]:
    """Split into pages that respect Discord's 1024-char embed-field limit."""
    pages: list[list[tuple[str, str, str]]] = []
    current: list[tuple[str, str, str]] = []

    for lesson in lessons:
        row = _row_values(lesson, timezone_name)
        candidate = current + [row]
        column_lengths = [
            len("\n".join(item[column] for item in candidate))
            for column in range(3)
        ]
        if current and any(length > DISCORD_FIELD_LIMIT for length in column_lengths):
            pages.append(current)
            current = [row]
        else:
            current = candidate

        if any(len(value) > DISCORD_FIELD_LIMIT for value in row):
            raise ValueError(
                f"Wpis '{getattr(lesson, 'subject', 'Zajęcia')}' jest za długi dla pola Discord Embed."
            )

    if current:
        pages.append(current)
    return pages


def _lesson_count_label(count: int) -> str:
    if count == 1:
        return "zajęcie"
    last_two = count % 100
    last_one = count % 10
    if last_two not in {12, 13, 14} and last_one in {2, 3, 4}:
        return "zajęcia"
    return "zajęć"


def build_daily_embeds(
    profile: dict[str, Any],
    lessons: list[Any],
    target_day: date,
    timezone_name: str,
    generated_at: datetime | None = None,
) -> list[dict[str, Any]]:
    """Build a clean three-column Discord Embed table for one profile/day."""
    label = _clean_cell(profile.get("label", profile.get("id", "Grupa")), "Grupa")
    group_id = _clean_cell(profile.get("grupa_id", ""), "")
    day_name = POLISH_DAYS[target_day.weekday()].upper()
    title = f"PLAN ZAJĘĆ · {day_name} · {target_day:%d.%m.%Y}"
    timestamp = (generated_at or datetime.now(ZoneInfo(timezone_name))).isoformat()

    common = {
        "title": title,
        "color": DISCORD_COLOR,
        "timestamp": timestamp,
    }

    if not lessons:
        embed = {
            **common,
            "description": (
                f"## 🎉 Jutro masz wolne!\n"
                f"**{label}** · grupa `{group_id}`\n\n"
                "W planie nie ma zajęć na ten dzień. Miłego dnia!"
            ),
        }
        return [embed]

    pages = _split_rows_for_discord(lessons, timezone_name)
    embeds: list[dict[str, Any]] = []
    for page_index, rows in enumerate(pages, start=1):
        page_title = title if len(pages) == 1 else f"{title} · CZĘŚĆ {page_index}/{len(pages)}"
        embeds.append({
            **common,
            "title": page_title,
            "fields": [
                {
                    "name": f"{row[0]}  ·  SALA {row[2]}",
                    "value": row[1],
                    "inline": False,
                }
                for row in rows
            ],
        })
    return embeds


def _validate_webhook(url: str) -> None:
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"discord.com", "discordapp.com"}
        or not parsed.path.startswith("/api/webhooks/")
    ):
        raise ValueError(
            "DISCORD_DAILY_WEBHOOK_URL nie wygląda na prawidłowy adres webhooka Discord."
        )


def send_embeds(webhook_url: str, embeds: list[dict[str, Any]], dry_run: bool = False) -> None:
    if dry_run:
        print("[DRY RUN] Wiadomość Discord (bez wysyłania):")
        print(json.dumps(embeds, ensure_ascii=False, indent=2))
        return

    _validate_webhook(webhook_url)
    session = requests.Session()
    payload_groups = [
        embeds[index:index + DISCORD_MAX_EMBEDS_PER_MESSAGE]
        for index in range(0, len(embeds), DISCORD_MAX_EMBEDS_PER_MESSAGE)
    ]

    for payload_embeds in payload_groups:
        payload = {
            "embeds": payload_embeds,
            "allowed_mentions": {"parse": []},
        }
        # wait=true asks Discord to return the created message object rather
        # than only acknowledging the webhook request with HTTP 204.
        last_error: Exception | None = None
        for attempt in range(1, 5):
            try:
                response = session.post(
                    webhook_url,
                    params={"wait": "true"},
                    json=payload,
                    timeout=(10, 30),
                )
                if response.status_code == 429:
                    try:
                        retry_after = float(response.json().get("retry_after", 1))
                    except (ValueError, TypeError, json.JSONDecodeError):
                        retry_after = 1.0
                    if attempt < 4:
                        delay = min(max(retry_after, 1.0), 30.0)
                        print(f"[WARN] Discord HTTP 429; ponawiam za {delay:.1f}s (próba {attempt}/4).")
                        time.sleep(delay)
                        continue
                elif 400 <= response.status_code < 500:
                    # Do not waste retries on permanent errors such as an invalid webhook (401/404).
                    raise RuntimeError(
                        f"Discord odrzucił webhook: HTTP {response.status_code}: {response.text[:500]}"
                    )
                elif response.status_code in {500, 502, 503, 504} and attempt < 4:
                    delay = min(2 ** (attempt - 1), 15)
                    print(f"[WARN] Discord HTTP {response.status_code}; ponawiam za {delay}s (próba {attempt}/4).")
                    time.sleep(delay)
                    continue
                response.raise_for_status()
                # With wait=true Discord should return the created message.
                try:
                    message = response.json()
                    if isinstance(message, dict) and message.get("id"):
                        print(f"[DISCORD] Potwierdzono przyjęcie wiadomości: id={message['id']}.")
                    else:
                        print("[DISCORD] Webhook zaakceptowany przez Discord.")
                except (ValueError, json.JSONDecodeError):
                    print("[DISCORD] Webhook zaakceptowany przez Discord.")
                last_error = None
                break
            except requests.RequestException as exc:
                last_error = exc
                if attempt >= 4:
                    break
                delay = min(2 ** (attempt - 1), 15)
                print(f"[WARN] Błąd sieci Discord ({exc}); ponawiam za {delay}s (próba {attempt}/4).")
                time.sleep(delay)
        if last_error is not None:
            raise RuntimeError(f"Nie udało się wysłać raportu do Discord po 4 próbach: {last_error}") from last_error


def run_daily_plan(
    config_path: Path,
    profile_id: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    target_day: date | None = None,
    webhook_url: str | None = None,
    now: datetime | None = None,
    sent_state_path: Path = DEFAULT_SENT_STATE,
) -> int:
    timezone_name, profiles = _load_config(config_path)
    tz = ZoneInfo(timezone_name)
    local_now = _as_local_datetime(now or datetime.now(tz), timezone_name)

    # Send tomorrow's plan from 18:00 onward; after midnight, keep retrying
    # the same calendar day's report until 05:59 (Europe/Warsaw).
    in_delivery_window = local_now.hour >= 18 or local_now.hour < 6
    if not force and not in_delivery_window:
        print(f"[SKIP] Lokalny czas {local_now:%H:%M} ({timezone_name}); okno raportu: 18:00-06:00.")
        return 0

    selected = [
        profile for profile in profiles
        if profile.get("enabled", True) and (not profile_id or profile.get("id") == profile_id)
    ]
    if profile_id and not any(profile.get("id") == profile_id for profile in profiles):
        raise ValueError(f"Nie znaleziono profilu '{profile_id}' w {config_path}.")
    if not selected:
        print("[INFO] Brak aktywnych profili do wysłania.")
        return 0

    target = target_day or (local_now.date() + timedelta(days=1) if local_now.hour >= 18 else local_now.date())
    sent_state: dict[str, Any] = {}
    if sent_state_path.is_file():
        sent_state = json.loads(sent_state_path.read_text(encoding="utf-8"))
    active_webhook = webhook_url or os.getenv("DISCORD_DAILY_WEBHOOK_URL", "").strip()
    if not dry_run and not active_webhook:
        raise RuntimeError(
            "Brak sekretu DISCORD_DAILY_WEBHOOK_URL w GitHub Actions."
        )

    for profile in selected:
        profile_id_value = str(profile.get("id", ""))
        if not force and sent_state.get(profile_id_value) == target.isoformat():
            print(f"[SKIP] Raport dla {profile_id_value} został już wysłany {target.isoformat()}.")
            continue
        profile_group = str(profile.get("grupa_id", "")).strip()
        if not profile_group:
            raise ValueError(f"Profil '{profile.get('id', '?')}' nie ma grupa_id.")

        events = fetch_schedule(
            grupa_id=profile_group,
            mode=os.getenv("SCRAPER_MODE", "planwat"),
            timezone_name=timezone_name,
        )
        daily_events = events_for_day(events, target, timezone_name)
        embeds = build_daily_embeds(
            profile=profile,
            lessons=daily_events,
            target_day=target,
            timezone_name=timezone_name,
            generated_at=local_now,
        )
        print(
            f"[PLAN] {profile.get('id')} ({profile_group}): "
            f"{target.isoformat()}, zajęć={len(daily_events)}"
        )
        send_embeds(active_webhook, embeds, dry_run=dry_run)
        if not dry_run and not force:
            sent_state[profile_id_value] = target.isoformat()
            sent_state_path.parent.mkdir(parents=True, exist_ok=True)
            sent_state_path.write_text(json.dumps(sent_state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Wysyła codzienny plan zajęć WAT na Discord."
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--profile", help="Wyślij plan tylko dla jednego profilu.")
    parser.add_argument("--dry-run", action="store_true", help="Pokaż raport bez wysyłania webhooka.")
    parser.add_argument("--force", action="store_true", help="Pomiń kontrolę okna 18:00-06:00 (np. ręczne uruchomienie).")
    parser.add_argument("--date", type=date.fromisoformat, help="Data raportu YYYY-MM-DD (testy).")
    args = parser.parse_args(argv)

    try:
        return run_daily_plan(
            config_path=args.config,
            profile_id=args.profile,
            dry_run=args.dry_run,
            force=args.force,
            target_day=args.date,
        )
    except Exception as exc:  # noqa: BLE001 - print a clear Action log error
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
