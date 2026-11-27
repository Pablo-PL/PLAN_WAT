from __future__ import annotations

import os
import requests

from models import SyncChange

WEEKDAYS_PL = ["pon.", "wt.", "śr.", "czw.", "pt.", "sob.", "niedz."]
MAX_DISCORD_CHARS = 1900


def _format_when(change: SyncChange) -> str:
    day = WEEKDAYS_PL[change.start.weekday()]
    return f"{day} {change.start.strftime('%H:%M')}"


def format_discord_message(
    label: str,
    grupa_id: str,
    changes: list[SyncChange],
) -> str:
    """Format a concise, readable Discord notification for timetable changes."""
    lines = [f"📅 **[{label} | {grupa_id}]**"]
    for ch in changes:
        when = _format_when(ch)
        if ch.kind == "added":
            room_part = f", s. {ch.room}" if ch.room else ""
            lines.append(f"➕ {ch.subject} ({ch.lesson_type}) – {when}{room_part}")
        elif ch.kind == "updated":
            detail = ch.details or "zaktualizowano dane"
            lines.append(f"✏️ {ch.subject} ({ch.lesson_type}) – zmiana: {detail}")
        elif ch.kind == "removed":
            lines.append(f"➖ {ch.subject} ({ch.lesson_type}) – {when} (usunięto z planu)")
    return "\n".join(lines)


def _split_message(text: str, limit: int = MAX_DISCORD_CHARS) -> list[str]:
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in text.splitlines():
        add_len = len(line) + (1 if current else 0)
        if current and current_len + add_len > limit:
            chunks.append("\n".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += add_len

    if current:
        chunks.append("\n".join(current))
    return chunks


def send_discord_notification(
    label: str,
    grupa_id: str,
    changes: list[SyncChange],
    webhook_url: str | None = None,
    dry_run: bool = False,
    timeout_seconds: int = 15,
) -> bool:
    """Send a Discord webhook notification only if changes exist.

    Returns True if a notification was sent (or printed in dry_run), False otherwise.
    """
    if not changes:
        return False

    message = format_discord_message(label=label, grupa_id=grupa_id, changes=changes)

    if dry_run:
        print(f"[DRY_RUN][Discord]\n{message}")
        return True

    resolved_url = (webhook_url or os.getenv("DISCORD_WEBHOOK_URL", "")).strip()
    if not resolved_url:
        print("[WARN] DISCORD_WEBHOOK_URL is not set; skipping Discord notification.")
        return False

    for chunk in _split_message(message):
        response = requests.post(
            resolved_url,
            json={"content": chunk},
            timeout=timeout_seconds,
        )
        response.raise_for_status()

    return True
