from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands, tasks

from gcal import create_calendar_client

log = logging.getLogger("kx2_events")
ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
TIMEZONE = ZoneInfo(CONFIG.get("timezone", "Europe/Warsaw"))
STATE_PATH = Path(os.getenv("DISCORD_EVENTS_STATE_PATH", ROOT / "state" / "discord_events.json"))
PROFILE_ID = os.getenv("DISCORD_EVENTS_PROFILE_ID", "pawel")
EVENTS_CHANNEL_ID = int(os.getenv("DISCORD_EVENTS_CHANNEL_ID", "1576186624742658128"))
REMINDERS_CHANNEL_ID = int(os.getenv("DISCORD_REMINDERS_CHANNEL_ID", "1576189127018283038"))
BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "")

# WAT timetable blocks. The fourth-to-fifth break is intentionally longer.
BLOCKS: dict[int, tuple[time, time]] = {
    1: (time(8, 0), time(9, 35)),
    2: (time(9, 50), time(11, 25)),
    3: (time(11, 40), time(13, 15)),
    4: (time(13, 30), time(15, 5)),
    5: (time(16, 0), time(17, 35)),
    6: (time(17, 50), time(19, 25)),
    7: (time(19, 40), time(21, 15)),
}
OWN_MARKER = "kx2_discord_events_v1"
REMINDER_DAYS = (7, 3, 1)


@dataclass(frozen=True)
class EventCommand:
    action: str
    fields: tuple[str, ...]


def parse_command(content: str) -> EventCommand:
    parts = [part.strip() for part in content.split("/")]
    if not parts or not parts[0]:
        raise ValueError("Podaj komendę. Wpisz `pomoc`.")
    action = parts[0].casefold()
    expected = {"dodaj": 5, "usuń": 2, "usun": 2, "zmień": 6, "zmien": 6, "lista": 1, "pomoc": 1}
    if action not in expected:
        raise ValueError("Nieznana komenda. Wpisz `pomoc`.")
    if len(parts) != expected[action]:
        raise ValueError(f"Nieprawidłowa liczba pól dla komendy `{parts[0]}`.")
    if any(not value for value in parts[1:]):
        raise ValueError("Żadne pole nie może być puste.")
    normalized = {"usun": "usuń", "zmien": "zmień"}.get(action, action)
    return EventCommand(normalized, tuple(parts[1:]))


def parse_event_fields(name: str, subject: str, block_text: str, date_text: str) -> tuple[datetime, datetime]:
    if not name or not subject:
        raise ValueError("Nazwa wydarzenia i przedmiot są wymagane.")
    if not re.fullmatch(r"[1-7]", block_text):
        raise ValueError("Blok musi być liczbą od 1 do 7.")
    if not re.fullmatch(r"[0-9]{2}[.][0-9]{2}[.][0-9]{4}", date_text):
        raise ValueError("Data musi mieć format DD.MM.YYYY.")
    try:
        event_date = datetime.strptime(date_text, "%d.%m.%Y").date()
    except ValueError as exc:
        raise ValueError("Data musi mieć format DD.MM.YYYY i być prawidłową datą.") from exc
    start_time, end_time = BLOCKS[int(block_text)]
    start = datetime.combine(event_date, start_time, tzinfo=TIMEZONE)
    end = datetime.combine(event_date, end_time, tzinfo=TIMEZONE)
    if end <= datetime.now(TIMEZONE):
        raise ValueError("Nie można dodać wydarzenia w przeszłości.")
    return start, end


def load_state(path: Path = STATE_PATH) -> dict[str, Any]:
    if not path.exists():
        return {"events": {}, "sent_reminders": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data.get("events"), dict) or not isinstance(data.get("sent_reminders"), list):
            raise ValueError("Invalid bot state structure")
        return data
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(f"Nie można bezpiecznie odczytać stanu bota: {exc}") from exc


def save_state(state: dict[str, Any], path: Path = STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def make_calendar_body(name: str, subject: str, start: datetime, end: datetime) -> dict[str, Any]:
    return {
        "summary": name,
        "description": f"Przedmiot: {subject}\nDodane przez bota KX2_WYDARZENIA.",
        "start": {"dateTime": start.isoformat(), "timeZone": str(TIMEZONE)},
        "end": {"dateTime": end.isoformat(), "timeZone": str(TIMEZONE)},
        "extendedProperties": {"private": {"kx2_owner": OWN_MARKER, "kx2_subject": subject}},
    }


class EventService:
    def __init__(self, calendar: Any, calendar_id: str, state_path: Path = STATE_PATH):
        self.calendar = calendar
        self.calendar_id = calendar_id
        self.state_path = state_path

    def _state(self) -> dict[str, Any]:
        return load_state(self.state_path)

    def add(self, name: str, subject: str, block: str, date_text: str) -> dict[str, Any]:
        start, end = parse_event_fields(name, subject, block, date_text)
        state = self._state()
        body = make_calendar_body(name, subject, start, end)
        created = self.calendar.insert_event(self.calendar_id, body)
        state["events"][created["id"]] = {
            "name": name, "subject": subject, "start": start.isoformat(),
            "end": end.isoformat(), "block": int(block),
        }
        save_state(state, self.state_path)
        return created

    def _owned_event(self, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        state = self._state()
        matches = [(eid, meta) for eid, meta in state["events"].items()
                   if meta["name"].casefold() == name.casefold()]
        if not matches:
            raise ValueError(f"Nie znaleziono wydarzenia: {name}")
        if len(matches) > 1:
            raise ValueError("Jest kilka wydarzeń o tej nazwie. Nadaj im unikalne nazwy.")
        event_id, meta = matches[0]
        events = {event.get("id"): event for event in self.calendar.list_events(self.calendar_id)}
        event = events.get(event_id)
        if not event or event.get("extendedProperties", {}).get("private", {}).get("kx2_owner") != OWN_MARKER:
            raise ValueError("Wydarzenie nie istnieje w kalendarzu lub nie jest własnością tego bota.")
        return {"id": event_id, **event}, {"state": state, "meta": meta}

    def delete(self, name: str) -> None:
        event, context = self._owned_event(name)
        self.calendar.delete_event(self.calendar_id, event["id"])
        state = context["state"]
        state["events"].pop(event["id"], None)
        state["sent_reminders"] = [key for key in state["sent_reminders"] if not key.startswith(event["id"] + ":")]
        save_state(state, self.state_path)

    def update(self, old_name: str, new_name: str, subject: str, block: str, date_text: str) -> dict[str, Any]:
        start, end = parse_event_fields(new_name, subject, block, date_text)
        event, context = self._owned_event(old_name)
        body = make_calendar_body(new_name, subject, start, end)
        updated = self.calendar.patch_event(self.calendar_id, event["id"], body)
        state = context["state"]
        state["events"][event["id"]] = {
            "name": new_name, "subject": subject, "start": start.isoformat(),
            "end": end.isoformat(), "block": int(block),
        }
        state["sent_reminders"] = [key for key in state["sent_reminders"] if not key.startswith(event["id"] + ":")]
        save_state(state, self.state_path)
        return updated

    def list_events(self) -> list[dict[str, Any]]:
        state = self._state()
        result = []
        for event_id, meta in state["events"].items():
            result.append({"id": event_id, **meta})
        return sorted(result, key=lambda item: item["start"])


def reminder_candidates(state: dict[str, Any], now: datetime) -> list[tuple[str, int, dict[str, Any]]]:
    if now.tzinfo is None:
        raise ValueError("now musi mieć strefę czasową.")
    today = now.astimezone(TIMEZONE).date()
    candidates = []
    for event_id, meta in state["events"].items():
        event_date = datetime.fromisoformat(meta["start"]).astimezone(TIMEZONE).date()
        days_left = (event_date - today).days
        if days_left not in REMINDER_DAYS:
            continue
        key = f"{event_id}:{days_left}:{today.isoformat()}"
        if key not in state["sent_reminders"]:
            candidates.append((key, days_left, meta))
    return candidates


class KX2EventsBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        profile = next((p for p in CONFIG["profiles"] if p["id"] == PROFILE_ID and p.get("enabled")), None)
        if not profile:
            raise RuntimeError(f"Brak aktywnego profilu Google Calendar: {PROFILE_ID}")
        self.service = EventService(create_calendar_client(PROFILE_ID), profile["calendar_id"])

    async def setup_hook(self) -> None:
        reminder_loop.start()

    async def on_ready(self) -> None:
        log.info("Zalogowano jako %s", self.user)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:
            return
        if message.channel.id != EVENTS_CHANNEL_ID:
            return
        try:
            command = parse_command(message.content)
            if command.action == "pomoc":
                await message.reply(
                    "**Komendy KX2_WYDARZENIA**\n"
                    "`dodaj / nazwa / przedmiot / blok / DD.MM.YYYY`\n"
                    "`usuń / nazwa`\n"
                    "`zmień / stara_nazwa / nowa_nazwa / przedmiot / blok / DD.MM.YYYY`\n"
                    "`lista`"
                )
            elif command.action == "dodaj":
                name, subject, block, date_text = command.fields
                self.service.add(name, subject, block, date_text)
                await message.reply(f"✅ Dodano **{name}** do Google Calendar.")
            elif command.action == "usuń":
                self.service.delete(command.fields[0])
                await message.reply(f"🗑️ Usunięto **{command.fields[0]}**.")
            elif command.action == "zmień":
                old_name, new_name, subject, block, date_text = command.fields
                self.service.update(old_name, new_name, subject, block, date_text)
                await message.reply(f"✏️ Zaktualizowano **{new_name}**.")
            elif command.action == "lista":
                events = self.service.list_events()
                if not events:
                    await message.reply("Brak wydarzeń dodanych przez bota.")
                else:
                    lines = [f"• **{e['name']}** — {datetime.fromisoformat(e['start']).strftime('%d.%m.%Y %H:%M')} ({e['subject']})" for e in events]
                    await message.reply("\n".join(lines[:50]))
        except (ValueError, RuntimeError, KeyError) as exc:
            await message.reply(f"⚠️ {exc}")
        except Exception:
            log.exception("Błąd obsługi komendy")
            await message.reply("❌ Wystąpił błąd. Szczegóły zapisano w logach.")
        await self.process_commands(message)


bot: KX2EventsBot | None = None


@tasks.loop(minutes=1)
async def reminder_loop() -> None:
    if bot is None:
        return
    now = datetime.now(TIMEZONE)
    if now.hour < 8:
        return
    channel = bot.get_channel(REMINDERS_CHANNEL_ID)
    if channel is None:
        try:
            channel = await bot.fetch_channel(REMINDERS_CHANNEL_ID)
        except discord.HTTPException:
            log.exception("Nie można pobrać kanału przypomnień")
            return
    state = load_state(STATE_PATH)
    candidates = reminder_candidates(state, now)
    for key, days_left, meta in candidates:
        await channel.send(
            f"🔔 **Przypomnienie: {meta['name']}**\n"
            f"Przedmiot: {meta['subject']}\n"
            f"Termin: {datetime.fromisoformat(meta['start']).strftime('%d.%m.%Y %H:%M')} "
            f"(za {days_left} {'dni' if days_left != 1 else 'dzień'})."
        )
        state["sent_reminders"].append(key)
        save_state(state, STATE_PATH)


@reminder_loop.before_loop
async def before_reminders() -> None:
    if bot is not None:
        await bot.wait_until_ready()


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    if not BOT_TOKEN or not EVENTS_CHANNEL_ID or not REMINDERS_CHANNEL_ID:
        raise SystemExit("Ustaw DISCORD_BOT_TOKEN, DISCORD_EVENTS_CHANNEL_ID i DISCORD_REMINDERS_CHANNEL_ID.")
    bot = KX2EventsBot()
    bot.run(BOT_TOKEN)
