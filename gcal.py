from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Protocol

from google.auth.transport.requests import Request
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar"]


class CalendarClientProtocol(Protocol):
    """Minimal interface for Google Calendar API v3 operations."""

    def list_events(
        self,
        calendar_id: str,
        time_min: str | None = None,
        time_max: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def insert_event(self, calendar_id: str, body: dict[str, Any]) -> dict[str, Any]: ...

    def patch_event(self, calendar_id: str, event_id: str, body: dict[str, Any]) -> dict[str, Any]: ...

    def delete_event(self, calendar_id: str, event_id: str) -> None: ...


def _load_json_env(value: str) -> dict[str, Any]:
    """Parse either a raw JSON string or a path to a JSON file."""
    stripped = value.strip().strip("\ufeff")  # strip whitespace and BOM
    if stripped.startswith("{"):
        return json.loads(stripped)
    path = Path(stripped)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    raise ValueError("Credential environment variable must contain JSON or an existing file path.")


def _load_service_account(raw: str):
    return service_account.Credentials.from_service_account_info(
        _load_json_env(raw),
        scopes=SCOPES,
    )


def load_google_credentials(profile_id: str | None = None):
    """Load Google Calendar credentials from environment variables.

    Resolution order:
      1. Per-profile Service Account JSON: GOOGLE_SERVICE_ACCOUNT_JSON_<PROFILE_ID_UPPER>
      2. Per-profile OAuth token JSON: GOOGLE_TOKEN_JSON_<PROFILE_ID_UPPER>
      3. Shared OAuth token JSON: GOOGLE_TOKEN_JSON
      4. Shared Service Account JSON: GOOGLE_SERVICE_ACCOUNT_JSON
    """
    if profile_id:
        suffix = profile_id.upper().replace("-", "_")
        per_profile_service_account = os.getenv(f"GOOGLE_SERVICE_ACCOUNT_JSON_{suffix}")
        if per_profile_service_account:
            return _load_service_account(per_profile_service_account)

        per_profile_token = os.getenv(f"GOOGLE_TOKEN_JSON_{suffix}")
        if per_profile_token:
            creds = Credentials.from_authorized_user_info(_load_json_env(per_profile_token), SCOPES)
            if creds.expired and creds.refresh_token:
                creds.refresh(Request())
            return creds

    shared_token = os.getenv("GOOGLE_TOKEN_JSON")
    if shared_token:
        creds = Credentials.from_authorized_user_info(_load_json_env(shared_token), SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
        return creds

    shared_service_account = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
    if shared_service_account:
        return _load_service_account(shared_service_account)

    if profile_id:
        raise RuntimeError(
            "Missing Google credentials. Set GOOGLE_SERVICE_ACCOUNT_JSON_"
            f"{profile_id.upper().replace('-', '_')}, GOOGLE_TOKEN_JSON_"
            f"{profile_id.upper().replace('-', '_')}, GOOGLE_TOKEN_JSON, or GOOGLE_SERVICE_ACCOUNT_JSON."
        )
    raise RuntimeError(
        "Missing Google credentials. Set GOOGLE_SERVICE_ACCOUNT_JSON or GOOGLE_TOKEN_JSON."
    )

class GoogleCalendarClient:
    """Direct wrapper around Google Calendar API v3 (list, insert, patch, delete)."""

    def __init__(self, credentials: Any) -> None:
        self._service = build("calendar", "v3", credentials=credentials, cache_discovery=False)

    def list_events(
        self,
        calendar_id: str,
        time_min: str | None = None,
        time_max: str | None = None,
    ) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        page_token: str | None = None

        while True:
            kwargs: dict[str, Any] = {
                "calendarId": calendar_id,
                "singleEvents": True,
                "maxResults": 2500,
            }
            if time_min:
                kwargs["timeMin"] = time_min
            if time_max:
                kwargs["timeMax"] = time_max
            if page_token:
                kwargs["pageToken"] = page_token

            response = self._service.events().list(**kwargs).execute()
            events.extend(response.get("items", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                break

        return events

    def insert_event(self, calendar_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._service.events().insert(calendarId=calendar_id, body=body).execute()

    def patch_event(self, calendar_id: str, event_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return (
            self._service.events()
            .patch(calendarId=calendar_id, eventId=event_id, body=body)
            .execute()
        )

    def delete_event(self, calendar_id: str, event_id: str) -> None:
        self._service.events().delete(calendarId=calendar_id, eventId=event_id).execute()


class DryRunCalendarClient:
    """In-memory / no-op Calendar client for DRY_RUN=true and offline testing."""

    def __init__(self, initial_events: list[dict[str, Any]] | None = None) -> None:
        self._events: dict[str, dict[str, Any]] = {}
        self._counter = 0
        for ev in initial_events or []:
            eid = str(ev["id"])
            self._events[eid] = ev

    def list_events(
        self,
        calendar_id: str,
        time_min: str | None = None,
        time_max: str | None = None,
    ) -> list[dict[str, Any]]:
        return list(self._events.values())

    def insert_event(self, calendar_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self._counter += 1
        eid = f"dryrun-{self._counter}"
        created = {"id": eid, **body}
        self._events[eid] = created
        return created

    def patch_event(self, calendar_id: str, event_id: str, body: dict[str, Any]) -> dict[str, Any]:
        existing = self._events.get(event_id, {"id": event_id})
        updated = {**existing, **body}
        self._events[event_id] = updated
        return updated

    def delete_event(self, calendar_id: str, event_id: str) -> None:
        self._events.pop(event_id, None)


def create_calendar_client(profile_id: str, dry_run: bool = False) -> CalendarClientProtocol:
    """Create either a DryRunCalendarClient or a live GoogleCalendarClient."""
    if dry_run:
        return DryRunCalendarClient()
    creds = load_google_credentials(profile_id=profile_id)
    return GoogleCalendarClient(creds)
