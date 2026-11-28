from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

from gcal import CalendarClientProtocol, create_calendar_client
from models import LessonEvent, ProfileConfig, ProfileSyncResult, SyncChange
from notifier import send_discord_notification
from scraper import fetch_schedule
from state_manager import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_STATE_DIR,
    assign_subject_color,
    is_sync_due,
    load_config,
    load_state,
    save_config,
    save_state,
)


def _is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _build_gcal_event_body(
    lesson: LessonEvent,
    grupa_id: str,
    slot_key: str,
    source_hash: str,
    color_id: str,
    timezone_name: str,
) -> dict[str, Any]:
    description_lines = [
        f"Typ: {lesson.lesson_type}",
        f"Grupa: {grupa_id}",
    ]
    if lesson.teacher:
        description_lines.append(f"Prowadzący: {lesson.teacher}")
    if lesson.room:
        description_lines.append(f"Sala: {lesson.room}")

    return {
        "summary": f"{lesson.subject} ({lesson.lesson_type})",
        "location": lesson.room,
        "description": "\n".join(description_lines),
        "colorId": color_id,
        "start": {
            "dateTime": lesson.start_iso,
            "timeZone": timezone_name,
        },
        "end": {
            "dateTime": lesson.end_iso,
            "timeZone": timezone_name,
        },
        "extendedProperties": {
            "private": {
                "wat_slot_key": slot_key,
                "wat_grupa_id": grupa_id,
                "wat_source_hash": source_hash,
            }
        },
    }


def _describe_diff(prev: dict[str, Any], lesson: LessonEvent) -> str:
    diffs: list[str] = []
    if prev.get("room", "") != lesson.room:
        old_room = prev.get("room") or "brak"
        new_room = lesson.room or "brak"
        diffs.append(f"sala {old_room} → {new_room}")
    if prev.get("teacher", "") != lesson.teacher:
        old_teacher = prev.get("teacher") or "brak"
        new_teacher = lesson.teacher or "brak"
        diffs.append(f"prowadzący {old_teacher} → {new_teacher}")
    if not diffs:
        diffs.append("zaktualizowano szczegóły zajęć")
    return ", ".join(diffs)


def _index_gcal_events(
    gcal_events: list[dict[str, Any]],
    tracked_events: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Map slot_key -> Google Calendar event using private extendedProperties or tracked gcal_event_id."""
    by_slot: dict[str, dict[str, Any]] = {}
    by_id: dict[str, dict[str, Any]] = {}

    for ev in gcal_events:
        eid = ev.get("id")
        if eid:
            by_id[str(eid)] = ev
        priv = (ev.get("extendedProperties") or {}).get("private") or {}
        slot_key = priv.get("wat_slot_key")
        if slot_key:
            by_slot[str(slot_key)] = ev

    for slot_key, tracked in tracked_events.items():
        if slot_key not in by_slot:
            gcal_id = tracked.get("gcal_event_id")
            if gcal_id and gcal_id in by_id:
                by_slot[slot_key] = by_id[gcal_id]

    return by_slot


def sync_profile(
    profile: ProfileConfig,
    calendar_client: CalendarClientProtocol | None = None,
    scraper_mode: str | None = None,
    fixture_path: str | Path | None = None,
    timezone_name: str = "Europe/Warsaw",
    state_dir: Path = DEFAULT_STATE_DIR,
    force: bool = False,
    dry_run: bool = False,
    webhook_url: str | None = None,
    now: datetime | None = None,
) -> ProfileSyncResult:
    """Run synchronization for a single user profile."""
    result = ProfileSyncResult(
        profile_id=profile.id,
        label=profile.label,
        grupa_id=profile.grupa_id,
    )

    if not profile.enabled and not force:
        result.skipped = True
        result.skip_reason = "profile disabled"
        return result

    state = load_state(profile.id, profile.grupa_id, state_dir=state_dir)
    current_time = now or datetime.now(timezone.utc)

    if not force and not is_sync_due(state, profile.interval_hours, now=current_time):
        result.skipped = True
        result.skip_reason = f"interval ({profile.interval_hours}h) not elapsed"
        return result

    client = calendar_client or create_calendar_client(profile_id=profile.id, dry_run=dry_run)

    lessons = fetch_schedule(
        grupa_id=profile.grupa_id,
        mode=scraper_mode,
        fixture_path=fixture_path,
        timezone_name=timezone_name,
    )
    scraped_by_slot: dict[str, LessonEvent] = {
        lesson.compute_slot_key(profile.grupa_id): lesson for lesson in lessons
    }

    gcal_events = client.list_events(profile.calendar_id)
    tracked_events: dict[str, dict[str, Any]] = state.setdefault("events", {})
    gcal_by_slot = _index_gcal_events(gcal_events, tracked_events)

    deleted_slots_list: list[str] = state.setdefault("deleted_slots", [])
    deleted_slots_set = set(deleted_slots_list)

    # 1. Detect manual deletion in Google Calendar:
    # Event existed in previous state, disappeared from Google Calendar,
    # and is still present in the university timetable for the exact same slot.
    for slot_key in list(tracked_events.keys()):
        if slot_key not in gcal_by_slot and slot_key in scraped_by_slot:
            if slot_key not in deleted_slots_set:
                deleted_slots_list.append(slot_key)
                deleted_slots_set.add(slot_key)
            tracked_events.pop(slot_key, None)

    # 2. Process scraped timetable slots (insert new / patch only on source_hash change)
    for slot_key, lesson in scraped_by_slot.items():
        if slot_key in deleted_slots_set:
            result.ignored_deleted += 1
            continue

        color_id = assign_subject_color(state, lesson.subject)
        source_hash = lesson.compute_source_hash()
        body = _build_gcal_event_body(
            lesson=lesson,
            grupa_id=profile.grupa_id,
            slot_key=slot_key,
            source_hash=source_hash,
            color_id=color_id,
            timezone_name=timezone_name,
        )

        if slot_key not in gcal_by_slot:
            created = client.insert_event(profile.calendar_id, body)
            tracked_events[slot_key] = {
                "gcal_event_id": created.get("id", ""),
                "source_hash": source_hash,
                "subject": lesson.subject,
                "lesson_type": lesson.lesson_type,
                "start": lesson.start_iso,
                "end": lesson.end_iso,
                "room": lesson.room,
                "teacher": lesson.teacher,
            }
            result.added += 1
            result.changes.append(
                SyncChange(
                    kind="added",
                    subject=lesson.subject,
                    lesson_type=lesson.lesson_type,
                    start=lesson.start,
                    room=lesson.room,
                    end=lesson.end,
                )
            )
        else:
            existing_gcal = gcal_by_slot[slot_key]
            prev_tracked = tracked_events.get(slot_key, {})
            if prev_tracked.get("source_hash") == source_hash:
                # Preserve user's manual edits in Google Calendar – only backfill
                # tracking entry if this slot wasn't tracked yet (e.g. first run
                # against a calendar that already has some events).
                if not prev_tracked:
                    tracked_events[slot_key] = {
                        "gcal_event_id": existing_gcal.get("id", ""),
                        "source_hash": source_hash,
                        "subject": lesson.subject,
                        "lesson_type": lesson.lesson_type,
                        "start": lesson.start_iso,
                        "end": lesson.end_iso,
                        "room": lesson.room,
                        "teacher": lesson.teacher,
                    }
                else:
                    # Keep gcal_event_id up-to-date in case it changed
                    tracked_events[slot_key]["gcal_event_id"] = existing_gcal.get("id", prev_tracked.get("gcal_event_id", ""))
                result.unchanged += 1
                continue

            diff_text = _describe_diff(prev_tracked, lesson)
            patched = client.patch_event(profile.calendar_id, existing_gcal["id"], body)
            tracked_events[slot_key] = {
                "gcal_event_id": patched.get("id", existing_gcal["id"]),
                "source_hash": source_hash,
                "subject": lesson.subject,
                "lesson_type": lesson.lesson_type,
                "start": lesson.start_iso,
                "end": lesson.end_iso,
                "room": lesson.room,
                "teacher": lesson.teacher,
            }
            result.updated += 1
            result.changes.append(
                SyncChange(
                    kind="updated",
                    subject=lesson.subject,
                    lesson_type=lesson.lesson_type,
                    start=lesson.start,
                    room=lesson.room,
                    details=diff_text,
                    end=lesson.end,
                )
            )

    # 3. Remove events that disappeared from the university timetable
    for slot_key in list(tracked_events.keys()):
        if slot_key not in scraped_by_slot:
            tracked = tracked_events.pop(slot_key)
            existing_gcal = gcal_by_slot.get(slot_key)
            if existing_gcal and existing_gcal.get("id"):
                client.delete_event(profile.calendar_id, existing_gcal["id"])
                result.removed += 1
                result.changes.append(
                    SyncChange(
                        kind="removed",
                        subject=tracked.get("subject", "Przedmiot"),
                        lesson_type=tracked.get("lesson_type", "Zajęcia"),
                        start=datetime.fromisoformat(tracked["start"]),
                        end=datetime.fromisoformat(tracked["end"]) if tracked.get("end") else None,
                        room=tracked.get("room", ""),
                    )
                )

    if not dry_run:
        state["last_successful_sync"] = current_time.isoformat()

    if result.changes and not dry_run:
        history = state.setdefault("recent_changes", [])
        for change in result.changes:
            history.append({
                "kind": change.kind,
                "subject": change.subject,
                "lesson_type": change.lesson_type,
                "start": change.start.isoformat(),
                "end": change.end.isoformat() if change.end else None,
                "room": change.room,
                "details": change.details,
                "recorded_at": current_time.isoformat(),
            })
        state["recent_changes"] = history[-50:]

    if result.changes and dry_run:
        send_discord_notification(
            label=profile.label,
            grupa_id=profile.grupa_id,
            changes=result.changes,
            webhook_url=webhook_url,
            dry_run=True,
        )
        return result

    # Persist notifications before attempting delivery. A later run retries any
    # undelivered batch instead of silently losing it after Calendar was updated.
    if result.changes and not dry_run:
        serialized_changes = [
            {
                "kind": change.kind,
                "subject": change.subject,
                "lesson_type": change.lesson_type,
                "start": change.start.isoformat(),
                "end": change.end.isoformat() if change.end else None,
                "room": change.room,
                "details": change.details,
            }
            for change in result.changes
        ]
        fingerprint_source = json.dumps(
            {"profile": profile.id, "changes": serialized_changes},
            ensure_ascii=False,
            sort_keys=True,
        )
        notification_id = hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest()
        pending = state.setdefault("pending_notifications", [])
        if not any(item.get("id") == notification_id for item in pending):
            pending.append({
                "id": notification_id,
                "label": profile.label,
                "grupa_id": profile.grupa_id,
                "changes": serialized_changes,
            })

    if not dry_run:
        save_state(state, state_dir=state_dir)

        # Delivery is at-least-once: failed batches remain in state for the next run.
        # Discord webhooks do not offer an idempotency key, so an ambiguous network
        # timeout can still result in a duplicate if Discord accepted the request.
        pending = state.setdefault("pending_notifications", [])
        for item in list(pending):
            try:
                pending_changes = [
                    SyncChange(
                        kind=raw["kind"],
                        subject=raw["subject"],
                        lesson_type=raw["lesson_type"],
                        start=datetime.fromisoformat(raw["start"]),
                        end=datetime.fromisoformat(raw["end"]) if raw.get("end") else None,
                        room=raw.get("room", ""),
                        details=raw.get("details", ""),
                    )
                    for raw in item.get("changes", [])
                ]
                delivered = send_discord_notification(
                    label=item.get("label", profile.label),
                    grupa_id=item.get("grupa_id", profile.grupa_id),
                    changes=pending_changes,
                    webhook_url=webhook_url,
                )
            except Exception as exc:  # noqa: BLE001 - keep the outbox for the next run
                print(f"[WARN] Discord notification {item.get('id', '?')} remains pending: {type(exc).__name__}")
                delivered = False
            if delivered:
                pending.remove(item)
                save_state(state, state_dir=state_dir)

    return result


def run_sync_all(
    config_path: Path = DEFAULT_CONFIG_PATH,
    state_dir: Path = DEFAULT_STATE_DIR,
    profile_id: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    scraper_mode: str | None = None,
    fixture_path: str | Path | None = None,
) -> list[ProfileSyncResult]:
    """Run synchronization for all matching profiles in config.json."""
    tz_name, _, profiles = load_config(config_path)
    selected = [p for p in profiles if not profile_id or p.id == profile_id]

    if profile_id and not selected:
        raise ValueError(f"Profile '{profile_id}' not found in {config_path}")

    results: list[ProfileSyncResult] = []
    for profile in selected:
        try:
            res = sync_profile(
                profile=profile,
                scraper_mode=scraper_mode,
                fixture_path=fixture_path,
                timezone_name=tz_name,
                state_dir=state_dir,
                force=force,
                dry_run=dry_run,
            )
        except Exception as exc:  # noqa: BLE001
            res = ProfileSyncResult(
                profile_id=profile.id,
                label=profile.label,
                grupa_id=profile.grupa_id,
                error=str(exc),
            )
        results.append(res)

    return results


def _print_status(config_path: Path, state_dir: Path) -> None:
    _, _, profiles = load_config(config_path)
    for p in profiles:
        st = load_state(p.id, p.grupa_id, state_dir=state_dir)
        status = "ENABLED" if p.enabled else "DISABLED"
        print(
            f"- {p.id} ({p.label}) | grupa={p.grupa_id} | {status} | "
            f"co {p.interval_hours}h | ostatni sync={st.get('last_successful_sync') or 'nigdy'} | "
            f"wydarzeń={len(st.get('events', {}))} | usuniętych ręcznie={len(st.get('deleted_slots', []))}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WAT Timetable -> Google Calendar Sync")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Path to config.json")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR, help="Path to state directory")
    parser.add_argument("--profile", type=str, default=None, help="Sync only this profile ID")
    parser.add_argument("--force", action="store_true", help="Ignore interval_hours and force sync")
    parser.add_argument("--dry-run", action="store_true", help="Do not write state, GCal, or Discord")
    parser.add_argument(
        "--mode",
        choices=["planwat", "live", "mock", "fixture"],
        default=None,
        help="Override SCRAPER_MODE (live, mock, fixture)",
    )
    parser.add_argument("--fixture", type=Path, default=None, help="Path to fixture JSON file")
    parser.add_argument("--status", "--list", dest="show_status", action="store_true", help="Show profiles and status")
    parser.add_argument("--set-interval", type=int, default=None, help="Update interval_hours for --profile")

    args = parser.parse_args(argv)

    if args.set_interval is not None:
        if not args.profile:
            parser.error("--set-interval requires --profile")
        tz_name, default_interval, profiles = load_config(args.config)
        updated = False
        for p in profiles:
            if p.id == args.profile:
                p.interval_hours = max(1, args.set_interval)
                updated = True
        if not updated:
            parser.error(f"Profile '{args.profile}' not found")
        save_config(profiles, tz_name, default_interval, args.config)
        print(f"Updated interval_hours for '{args.profile}' to {max(1, args.set_interval)}h.")
        return 0

    if args.show_status:
        _print_status(args.config, args.state_dir)
        return 0

    force = args.force or _is_truthy(os.getenv("FORCE_SYNC"))
    dry_run = args.dry_run or _is_truthy(os.getenv("DRY_RUN"))

    results = run_sync_all(
        config_path=args.config,
        state_dir=args.state_dir,
        profile_id=args.profile,
        force=force,
        dry_run=dry_run,
        scraper_mode=args.mode,
        fixture_path=args.fixture,
    )

    has_error = False
    for r in results:
        if r.error:
            has_error = True
            print(f"[ERROR] {r.profile_id} ({r.grupa_id}): {r.error}", file=sys.stderr)
        elif r.skipped:
            print(f"[SKIP]  {r.profile_id} ({r.grupa_id}): {r.skip_reason}")
        else:
            print(
                f"[OK]    {r.profile_id} ({r.grupa_id}): "
                f"+{r.added} ~{r.updated} -{r.removed} (unchanged={r.unchanged}, ignored_deleted={r.ignored_deleted})"
            )

    return 1 if has_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
