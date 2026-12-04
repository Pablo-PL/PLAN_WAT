"""
auth_oauth.py – skrypt do autoryzacji OAuth2 Google Calendar.

Uruchom go lokalnie, aby wygenerować token.json dla danego profilu.
Następnie zapisz wydrukowany JSON jako sekret GitHub
(GOOGLE_TOKEN_JSON_<PROFIL_ID>) w ustawieniach repozytorium.

Użycie:
  python auth_oauth.py --profile pawel

Wymagania:
  - Plik credentials.json pobrany z Google Cloud Console
    (Credentials → OAuth 2.0 Client IDs → Desktop app).
  - Zainstalowane: google-auth-oauthlib (zawarte w requirements.txt).

UWAGA: credentials.json oraz wygenerowane token_*.json są ignorowane w .gitignore.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/calendar"]
DEFAULT_CREDENTIALS_PATH = Path("credentials.json")


def authorize(profile_id: str, credentials_path: Path = DEFAULT_CREDENTIALS_PATH) -> Credentials:
    token_path = Path(f"token_{profile_id}.json")
    creds: Credentials | None = None

    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError as exc:
            # A revoked refresh token cannot be repaired. Start a new consent
            # flow so the user can replace the corresponding GitHub secret.
            if "invalid_grant" not in str(exc):
                raise
            print("Zapisany token został cofnięty lub wygasł. Uruchamiam ponowną autoryzację Google.")
            creds = None

    if not creds or not creds.valid:
        if not credentials_path.exists():
            raise FileNotFoundError(
                f"Brak pliku {credentials_path}. Pobierz go z Google Cloud Console "
                "(Credentials → OAuth 2.0 Client IDs → Desktop app)."
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
        creds = flow.run_local_server(port=0)

    token_path.write_text(creds.to_json(), encoding="utf-8")
    print(f"\n✅ Nowy token zapisany w: {token_path}")
    print("\n--- Skopiuj poniższy JSON jako wartość sekretu GitHub ---")
    token_dict = json.loads(token_path.read_text(encoding="utf-8"))
    print(json.dumps(token_dict))
    print(f"\n--- Zaktualizuj sekret: GOOGLE_TOKEN_JSON_{profile_id.upper()} ---")
    return creds


def main() -> None:
    parser = argparse.ArgumentParser(description="Autoryzacja OAuth2 Google Calendar dla profilu WAT Calendar Sync")
    parser.add_argument("--profile", required=True, help="ID profilu (np. pawel)")
    parser.add_argument(
        "--credentials",
        type=Path,
        default=DEFAULT_CREDENTIALS_PATH,
        help="Ścieżka do credentials.json (domyślnie: ./credentials.json)",
    )
    args = parser.parse_args()
    authorize(profile_id=args.profile, credentials_path=args.credentials)


if __name__ == "__main__":
    main()
