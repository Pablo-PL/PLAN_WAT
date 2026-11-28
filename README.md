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

- **Google Calendar** (jedna z opcji):
  - `GOOGLE_SERVICE_ACCOUNT_JSON` – zawartość JSON klucza Service Account (każdy zaufany użytkownik udostępnia swój kalendarz Google adresowi e-mail konta serwisowego z uprawnieniem *Introduce changes to events*), **lub**
  - `GOOGLE_TOKEN_JSON` (ewentualnie per profil: `GOOGLE_TOKEN_JSON_JAN`, `GOOGLE_TOKEN_JSON_ANNA`) – zautoryzowany token OAuth2 w formacie JSON.
- **Discord**:
  - `DISCORD_WEBHOOK_URL` – adres webhooka wybranego kanału Discord.

W repozytorium GitHub przejdź do **Settings → Secrets and variables → Actions** i dodaj powyższe sekrety (`GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_TOKEN_JSON`, `DISCORD_WEBHOOK_URL`).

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

## Bot Discord KX2_WYDARZENIA

Bot obsługuje komendy na kanale `#wydarzenia` i wysyła przypomnienia na `#przypomnienia_kx2`. Korzysta z profilu Google Calendar wskazanego przez `DISCORD_EVENTS_PROFILE_ID` (domyślnie `pawel`). Wydarzenia są oznaczane prywatnym znacznikiem `kx2_discord_events_v1`; operacje zmiany i usuwania są ograniczone do identyfikatorów zapisanych w osobnym pliku `state/discord_events.json`. Plik `state/pawel.json` nie jest używany ani modyfikowany przez bota.

### Komendy

Wiadomości wpisuj na skonfigurowanym kanale wydarzeń:

```text
dodaj / Egzamin z matematyki / Matematyka / 3 / 15.12.2026
usuń / Egzamin z matematyki
zmień / Egzamin z matematyki / Kolokwium z matematyki / Matematyka / 2 / 16.12.2026
lista
pomoc
```

Data ma dokładny format `DD.MM.YYYY`. Bloki: 1 (08:00–09:35), 2 (09:50–11:25), 3 (11:40–13:15), 4 (13:30–15:05), 5 (16:00–17:35), 6 (17:50–19:25), 7 (19:40–21:15). Przypomnienia są wysyłane o 08:00 czasu `Europe/Warsaw`, 7, 3 i 1 dzień przed wydarzeniem.

### Konfiguracja i uruchomienie

1. W Discord Developer Portal włącz **Message Content Intent** dla bota.
2. Zaproś bota na serwer z uprawnieniami View Channels, Read Message History i Send Messages dla obu kanałów.
3. Ustaw zmienne środowiskowe: `DISCORD_BOT_TOKEN`, `DISCORD_EVENTS_CHANNEL_ID`, `DISCORD_REMINDERS_CHANNEL_ID`. Opcjonalnie ustaw `DISCORD_EVENTS_PROFILE_ID` (domyślnie `pawel`) oraz `DISCORD_EVENTS_STATE_PATH`.
4. Skonfiguruj Google Calendar credentials zgodnie z sekcją powyżej.
5. Uruchom `pip install -r requirements.txt`, a następnie `python events_bot.py`.

Bot wymaga stale działającego procesu z połączeniem Discord Gateway. Można go uruchomić w kontenerze z `Dockerfile`; katalog zawierający `state/discord_events.json` musi być podłączony jako trwały wolumen, ponieważ bez niego stan przypomnień zostanie utracony po odtworzeniu kontenera. Nie uruchamiaj wielu instancji bota równocześnie na tym samym pliku stanu.

Testy logiki bota: `pytest -q tests/test_events_bot.py`.
