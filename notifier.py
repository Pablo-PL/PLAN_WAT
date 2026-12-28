from __future__ import annotations

import os
import random
import time
from typing import Any

import requests

from models import SyncChange

COLOR_ADDED = 0x00C853
COLOR_REMOVED = 0xF44336
COLOR_UPDATED = 0xFF9800
WEEKDAYS_PL = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]
MAX_EMBEDS_PER_REQUEST = 10
MAX_RETRIES = 4


def _format_date(value) -> str:
    return f"{WEEKDAYS_PL[value.weekday()]}, {value:%d.%m.%Y}"


def _format_block(change: SyncChange) -> str:
    start = change.start.strftime("%H:%M")
    end = change.end.strftime("%H:%M") if change.end else "—"
    return f"{start} – {end}"


def _change_style(change: SyncChange) -> tuple[str, str, int]:
    details = (change.details or "").lower()
    if change.kind == "added":
        return "DODANIE", "🟢", COLOR_ADDED
    if change.kind == "removed":
        return "USUNIĘCIE", "🔴", COLOR_REMOVED
    if change.kind == "updated" and "sala " in details:
        return "ZMIANA SALI", "🟠", COLOR_UPDATED
    if change.kind == "updated" and ("godzin" in details or "termin" in details):
        return "ZMIANA TERMINU", "🟠", COLOR_UPDATED
    return "MODYFIKACJA", "🟠", COLOR_UPDATED


def format_discord_embeds(label: str, grupa_id: str, changes: list[SyncChange]) -> list[dict[str, Any]]:
    """Build readable, color-coded embeds. Each embed represents one timetable change."""
    embeds: list[dict[str, Any]] = []
    for change in changes:
        category, marker, color = _change_style(change)
        fields = [
            {"name": "Data", "value": _format_date(change.start), "inline": True},
            {"name": "Godziny", "value": _format_block(change), "inline": True},
            {"name": "Przedmiot · typ", "value": f"{change.subject} · {change.lesson_type}"[:1024], "inline": False},
            {"name": "Sala", "value": (change.room or "—")[:1024], "inline": True},
        ]
        if change.details:
            fields.append({"name": "Co się zmieniło", "value": change.details[:1024], "inline": False})
        embed: dict[str, Any] = {
            "title": grupa_id,
            "description": f"{marker} **{category}**",
            "author": {"name": label},
            "color": color,
            "fields": fields,
            "footer": {"text": "WAT · automatyczna synchronizacja planu"},
        }
        embeds.append(embed)
    return embeds


def _retry_delay(response: requests.Response | None, attempt: int) -> float:
    if response is not None and response.status_code == 429:
        try:
            return min(max(float(response.json().get("retry_after", 1)), 0.5), 30.0)
        except (ValueError, TypeError, requests.exceptions.JSONDecodeError):
            pass
    return min(2 ** attempt + random.random(), 15.0)


def send_discord_notification(
    label: str,
    grupa_id: str,
    changes: list[SyncChange],
    webhook_url: str | None = None,
    dry_run: bool = False,
    timeout_seconds: int = 15,
) -> bool:
    """Send embeds with bounded retries; return False when delivery remains pending."""
    if not changes:
        return False
    embeds = format_discord_embeds(label=label, grupa_id=grupa_id, changes=changes)
    if dry_run:
        import json
        print("[DRY_RUN][Discord]")
        for embed in embeds:
            print(json.dumps({"embeds": [embed]}, ensure_ascii=False, indent=2))
        return True

    resolved_url = (webhook_url or os.getenv("DISCORD_WEBHOOK_URL", "")).strip()
    if not resolved_url:
        print("[WARN] DISCORD_WEBHOOK_URL is not set; notification remains pending.")
        return False

    session = requests.Session()
    for offset in range(0, len(embeds), MAX_EMBEDS_PER_REQUEST):
        batch = embeds[offset:offset + MAX_EMBEDS_PER_REQUEST]
        payload = {
            "embeds": batch,
            "allowed_mentions": {"parse": []},
        }
        delivered = False
        for attempt in range(MAX_RETRIES + 1):
            response = None
            try:
                response = session.post(
                    resolved_url,
                    params={"wait": "true"},
                    json=payload,
                    timeout=timeout_seconds,
                )
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt < MAX_RETRIES:
                        delay = _retry_delay(response, attempt)
                        print(
                            f"[WARN] Discord HTTP {response.status_code}; retrying in {delay:.1f}s "
                            f"(attempt {attempt + 1}/{MAX_RETRIES + 1})."
                        )
                        time.sleep(delay)
                        continue
                elif 400 <= response.status_code < 500:
                    print(
                        f"[WARN] Discord rejected webhook with HTTP {response.status_code}; "
                        "notification remains pending."
                    )
                    return False
                response.raise_for_status()
                msg_id = None
                try:
                    data = response.json()
                    if isinstance(data, dict):
                        msg_id = data.get("id")
                except (ValueError, TypeError, requests.exceptions.JSONDecodeError):
                    msg_id = None
                if msg_id:
                    print(f"[DISCORD] Confirmed delivery: id={msg_id} ({len(batch)} embeds).")
                else:
                    print(f"[DISCORD] Webhook accepted ({len(batch)} embeds).")
                delivered = True
                break
            except requests.RequestException as exc:
                if attempt >= MAX_RETRIES:
                    print(f"[WARN] Discord delivery failed after {MAX_RETRIES + 1} attempts: {type(exc).__name__}")
                    break
                delay = _retry_delay(response, attempt)
                print(
                    f"[WARN] Discord request error ({type(exc).__name__}); retrying in {delay:.1f}s "
                    f"(attempt {attempt + 1}/{MAX_RETRIES + 1})."
                )
                time.sleep(delay)
        if not delivered:
            return False
    return True
