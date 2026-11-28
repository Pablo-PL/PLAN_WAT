from __future__ import annotations

import os
import requests

from models import SyncChange

COLOR_ADDED = 0x00C853
COLOR_REMOVED = 0xF44336
COLOR_UPDATED = 0xFF9800
WEEKDAYS_PL = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]
MAX_EMBEDS_PER_REQUEST = 10


def _format_date(value) -> str:
    return f"{WEEKDAYS_PL[value.weekday()]}, {value:%d.%m.%Y}"


def _format_block(change: SyncChange) -> str:
    start = change.start.strftime("%H:%M")
    end = change.end.strftime("%H:%M") if change.end else "—"
    return f"{start} – {end}"


def _change_style(change: SyncChange) -> tuple[str, str, int]:
    if change.kind == "added":
        return "DODANIE", "🟢", COLOR_ADDED
    if change.kind == "removed":
        return "USUNIĘCIE", "🔴", COLOR_REMOVED
    if change.kind == "updated" and "sala " in (change.details or "").lower():
        return "MODYFIKACJA SALI", "🟠", COLOR_UPDATED
    return "MODYFIKACJA", "🟠", COLOR_UPDATED


def format_discord_embeds(label: str, grupa_id: str, changes: list[SyncChange]) -> list[dict]:
    """Build one color-coded Discord embed per timetable change."""
    embeds = []
    for change in changes:
        category, marker, color = _change_style(change)
        fields = [
            {"name": "Data", "value": _format_date(change.start), "inline": True},
            {"name": "Blok", "value": _format_block(change), "inline": True},
            {"name": "Przedmiot – typ", "value": f"{change.subject} – {change.lesson_type}", "inline": False},
            {"name": "Sala", "value": change.room or "—", "inline": True},
        ]
        if change.kind == "updated" and change.details and "sala " not in change.details.lower():
            fields.append({"name": "Szczegóły", "value": change.details[:1024], "inline": False})
        embeds.append({
            "title": f"**{grupa_id}**",
            "description": f"{marker} **{category}**",
            "color": color,
            "fields": fields,
        })
    return embeds


def send_discord_notification(
    label: str,
    grupa_id: str,
    changes: list[SyncChange],
    webhook_url: str | None = None,
    dry_run: bool = False,
    timeout_seconds: int = 15,
) -> bool:
    """Send separate color-coded embeds for timetable changes."""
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
        print("[WARN] DISCORD_WEBHOOK_URL is not set; skipping Discord notification.")
        return False
    for offset in range(0, len(embeds), MAX_EMBEDS_PER_REQUEST):
        response = requests.post(
            resolved_url,
            json={"embeds": embeds[offset:offset + MAX_EMBEDS_PER_REQUEST], "allowed_mentions": {"parse": []}},
            timeout=timeout_seconds,
        )
        response.raise_for_status()
    return True
