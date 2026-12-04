# WAT Calendar Sync

Automatyczna synchronizacja planu zajęć WAT (`https://planzajec.wcy.wat.edu.pl/pl/rozklad?grupa_id=...`) z **Google Calendar API v3** dla wielu zaufanych profili użytkowników w jednym repozytorium, z krótkimi powiadomieniami na Discordzie przez Webhook.

## Struktura projektu

- `config.json` – konfiguracja profili (`id`, `label`, `grupa_id`, `calendar_id`, `interval_hours`, `enabled`) bez sekretów.
- `models.py` – modele danych (`LessonEvent`, `ProfileConfig`, `SyncChange`, `ProfileSyncResult`) oraz obliczanie `slot_key` i `source_hash`.
- `scraper.py` – pobieranie i parsowanie planu WAT (`planwat` – zalecane źródło, `live`, `fixture`, `mock`).
- `gcal.py` – bezpośredni klient Google Calendar API v3 (`list`, `insert`, `patch`, `delete`) + `DryRunCalendarClient`.
- `state_manager.py` – atomowy zapis plików `state/<profil>.json` (`subject_colors`, `deleted_slots`, `events`, `pending_notifications`, `last_successful_sync`).
- `notifier.py` – kolorowe embedy Discorda, ograniczone ponawianie błędnych wysyłek i kontrola limitów webhooka.
- `sync.py` – główna logika synchronizacji oraz CLI.
- `app.py` – lekki panel webowy (Flask) do wyboru profilu, podglądu stanu, zmiany `interval_hours` i wymuszania synchronizacji.
- `.github/workflows/sync.yml` – harmonogram GitHub Actions (tick co godzinę + `workflow_dispatch`, automatyczny commit i push do `state/`).

## Szybkie uruchomienie lokalne

1. Zainstaluj zależności:
   ```bash
   pip install -r requirements.txt
   ```
2. Uzupełnij `config.json` (wpisz prawdziwe `grupa_id` i `calendar_id`).
3. Przetestuj logikę offline na danych testowych (`mock` lub `fixture`) w trybie `dry-run`:
   ```bash
   python sync.py --mode mock --dry-run --force
   ```
4. Uruchom panel webowy do zarządzania profilami:
   ```bash
   python app.py
   ```
   Następnie otwórz `http://127.0.0.1:5000`.

### Przydatne komendy CLI (`sync.py`)

- Podgląd statusu wszystkich profili:
  ```bash
  python sync.py --status
  ```
- Zmiana interwału dla wybranego profilu (np. na 6 godzin):
  ```bash
  python sync.py --profile jan --set-interval 6
  ```
- Wymuszenie synchronizacji wybranego profilu:
  ```bash
  python sync.py --profile jan --force
  ```

## Konfiguracja sekretów (lokalnie i w GitHub Actions)

Żadne klucze nie są zapisywane w repozytorium. Aplikacja pobiera poświadczenia ze zmiennych środowiskowych:

- **Google Calendar**:
  - konto serwisowe: `GOOGLE_SERVICE_ACCOUNT_JSON` (wspólne) lub `GOOGLE_SERVICE_ACCOUNT_JSON_<PROFILE_ID>` (dla jednego profilu); udostępnij odpowiedni kalendarz adresowi e-mail konta serwisowego z prawem zmiany wydarzeń;
  - OAuth2: `GOOGLE_TOKEN_JSON` (wspólny) lub `GOOGLE_TOKEN_JSON_<PROFILE_ID>` (dla jednego profilu).
- **Discord**:
  - `DISCORD_WEBHOOK_URL` – adres webhooka wybranego kanału Discord.

W repozytorium GitHub przejdź do **Settings → Secrets and variables → Actions** i dodaj powyższe sekrety (`GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_TOKEN_JSON`, `DISCORD_WEBHOOK_URL`).

## Trwałe uwierzytelnianie profilu Pawła

Dla profilu `pawel` konto serwisowe ma pierwszeństwo przed tokenami OAuth. Jego refresh nie zależy od zgody użytkownika ani statusu aplikacji OAuth.

1. W Google Cloud utwórz konto serwisowe w projekcie z włączonym Google Calendar API.
2. Utwórz klucz JSON i zapisz jego pełną zawartość jako sekret repozytorium `GOOGLE_SERVICE_ACCOUNT_JSON_PAWEL`. Nie dodawaj pliku klucza do repozytorium.
3. Udostępnij kalendarz `pawel` adresowi e-mail konta serwisowego z uprawnieniem **Make changes to events**.
4. Uruchom workflow **Sync WAT Timetable** dla profilu `pawel`. Konto serwisowe jest wybierane przed `GOOGLE_TOKEN_JSON_PAWEL`, więc pozostały token OAuth nie przejmie uwierzytelniania tego profilu.

Konta serwisowe mają stałe klucze prywatne zamiast refresh tokenów użytkownika. Przechowuj klucz jako GitHub Secret i rotuj go, jeśli zostanie ujawniony.

## Odzyskanie cofniętego tokenu Google

Błąd `invalid_grant: Token has been expired or revoked` oznacza, że Google odrzucił refresh token zapisany w sekrecie. Nie da się go naprawić przez ponowne uruchomienie workflow — trzeba przejść ponowną autoryzację Google i podmienić sekret.

1. Na komputerze z plikiem OAuth `credentials.json` pobierz repozytorium i zainstaluj zależności: `pip install -r requirements.txt`.
2. Uruchom `python auth_oauth.py --profile pawel` i zaloguj się na konto mające dostęp do kalendarza.
3. Skopiuj wypisany JSON tokenu.
4. W GitHub otwórz **Settings → Secrets and variables → Actions → GOOGLE_TOKEN_JSON_PAWEL → Update**, wklej nowy JSON i zapisz.
5. Uruchom ponownie workflow **Sync WAT Timetable**.

Skrypt wykrywa teraz odpowiedź `invalid_grant` dla lokalnego tokenu, uruchamia nową zgodę Google i zapisuje nowy token. Nie wklejaj JSON tokenu do repozytorium ani zgłoszenia.

## Testy

```bash
python -m compileall -q .
pytest -q
```

GitHub Actions uruchamia te kontrole automatycznie dla pull requestów i zmian na gałęziach `main` oraz `improve/**`.

## Powiadomienia Discord i odzyskiwanie po błędach

- Każda zmiana planu tworzy osobny embed; profil jest pokazany jako autor, a szczegóły modyfikacji są wyświetlane również przy zmianie sali.
- Wysyłki są dzielone na paczki po maksymalnie 10 embedów i ponawiane przy błędach przejściowych / HTTP 429.
- Zmiany oczekujące na Discord są zapisywane w `pending_notifications` przed próbą wysyłki. Nieudana wysyłka pozostaje w stanie i jest ponawiana przy następnym uruchomieniu synchronizacji.
- To mechanizm *at-least-once*: webhook Discorda nie zapewnia klucza idempotencji, więc w przypadku timeoutu po przyjęciu wiadomości przez Discord możliwy jest duplikat przy ponowieniu.
- Workflow synchronizacji i raportu dziennego używają wspólnej blokady, aby nie nadpisywać sobie równoległych zmian w katalogu `state/`.

## Dopasowanie parsera (`scraper.py`) do zmian na stronie WAT

Funkcja `parse_wat_html` w `scraper.py` jest odizolowana od reszty logiki. Po pobraniu rzeczywistego HTML strony `https://planzajec.wcy.wat.edu.pl/pl/rozklad?grupa_id=WCY25KX2S0` wystarczy w razie potrzeby dostosować selektory CSS w `_parse_html_blocks` lub wzorzec JSON w `_parse_embedded_json`.


## Daily Discord report reliability

The daily report workflow retries on a 5-minute schedule from 18:00 through 05:59 in the `Europe/Warsaw` timezone. It reports the next calendar day's timetable before midnight; if delivery fails, retries continue after midnight for that same report date until 05:59. The Python sender retries transient Discord/network failures up to four attempts, honors Discord HTTP 429 retry delays, and requests a webhook response (`wait=true`) so successful message acceptance can be logged. The report workflow shares the `wat-state-repository` concurrency lock with timetable sync to prevent concurrent writes to `state/`.

### Failure alerts and independent trigger

- Add the repository Actions secret `DISCORD_ALERT_WEBHOOK_URL` pointing to a **separate Discord channel/webhook**. If the report workflow fails, it will post a failure alert there. Without this secret, the run summary and Actions failure remain available, but no separate Discord alert can be delivered.
- The workflow accepts `repository_dispatch` event type `daily-plan` as a secondary trigger. An external scheduler can POST to GitHub's `/repos/Pablo-PL/PLAN_WAT/dispatches` endpoint with `event_type: daily-plan`. Configure that scheduler with a fine-grained token with permission to dispatch repository events; store the token only in that external scheduler, never in this repository. GitHub's built-in schedule remains best-effort and is not a guaranteed clock.
- For the strongest independent fallback, configure an external scheduler (for example cron-job.org) to dispatch the event every 5 minutes during the desired local window. The external scheduler must account for CET/CEST or simply dispatch all day; the Python script filters the allowed Warsaw-time window (18:00–05:59).
- Discord webhooks do not provide an idempotency key. A network timeout after Discord accepted a message can still produce a duplicate on retry; exactly-once delivery cannot be guaranteed.


### Konfiguracja zewnętrznego wyzwalacza (cron-job.org)

1. Utwórz fine-grained personal access token dla wyłącznie repozytorium `Pablo-PL/PLAN_WAT`.
2. Nadaj mu wyłącznie uprawnienie repository **Contents: Read and write**. Endpoint `POST /repos/{owner}/{repo}/dispatches` wymaga `Contents: write`.
3. W cron-job.org utwórz zadanie HTTP POST kierowane na `https://api.github.com/repos/Pablo-PL/PLAN_WAT/dispatches`.
4. Nagłówki: `Accept: application/vnd.github+json`, `Authorization: Bearer TWÓJ_TOKEN`, `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`.
5. Treść JSON: `{"event_type":"daily-plan"}`.
6. Ustaw częstotliwość co 5 minut. Możesz uruchamiać je przez całą dobę — skrypt sam odrzuci wywołania poza oknem 18:00–05:59 czasu Europe/Warsaw.
7. Token przechowuj wyłącznie w bezpiecznej konfiguracji zadania cron-job.org; nie wklejaj go do repozytorium, kodu ani Discorda.

### Test webhooka awaryjnego

W GitHub Actions wybierz workflow **Test Discord failure alert** i kliknij **Run workflow**. Powinien pojawić się testowy komunikat na kanale podpiętym pod `DISCORD_ALERT_WEBHOOK_URL`. Ten test sprawdza sam sekret i endpoint Discorda, nie symuluje awarii raportu.
