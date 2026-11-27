# WAT timetable sync — PlanWAT source

## Pliki do podmiany

1. Zastąp plik `scraper.py` w katalogu głównym repozytorium zawartością pliku `scraper_planwat.py` (po pobraniu zmień nazwę na `scraper.py`).
2. Zastąp `.github/workflows/sync.yml` plikiem `sync_planwat.yml` (po pobraniu zmień nazwę na `sync.yml`).
3. Zacommituj zmiany i uruchom workflow ręcznie z `dry_run = true`, `force = true`.

## Źródło danych

Scraper pobiera pliki iCalendar bezpośrednio z gałęzi `data` repozytorium `kilerdevs/PlanWAT`, a nie z GitHub Pages. Dzięki temu nie korzysta ze starego cache opublikowanej strony. Semestr jest dobierany na podstawie metadanych `X-PLAN-SEMESTER-START` i `X-PLAN-SEMESTER-END`.

Domyślnie wykrywa bieżący rok akademicki i sprawdza foldery `zima` oraz `lato`. Można wymusić folder przez zmienną środowiskową `PLANWAT_TERM`, np. `2026-27-zima`.

## Zabezpieczenia

- Weryfikuje `X-PLAN-GROUP` — nie przyjmie kalendarza innej grupy.
- Wymaga prawidłowego dokumentu `VCALENDAR` i metadanych zakresu semestru.
- Pomija wydarzenia anulowane, całodniowe i wpisy-placeholder/wojskowe zgodnie z dotychczasową logiką scrapera.
- Przerywa działanie przy pustym kalendarzu, błędnej odpowiedzi lub braku pliku zamiast synchronizować pusty plan.
- Zachowuje dotychczasowy interfejs `fetch_schedule()` i tryby `live`, `fixture`, `mock`; domyślny tryb zmienia się na `planwat`.

## Różnice względem oficjalnej strony

PlanWAT jest projektem nieoficjalnym. W opublikowanym ICS są nazwa przedmiotu, typ zajęć, czas i sala, ale nie ma nazwisk prowadzących — pole `teacher` pozostaje puste. Identyfikatory `raw_id` zachowują stary format z grupą, datą, blokiem i indeksem wpisu, jednak indeks pochodzi teraz z kolejności wydarzeń w ICS, więc przy pierwszej synchronizacji część identyfikatorów może się różnić od historycznych.

## Test

Po rozpakowaniu można uruchomić `python test_planwat_parser.py`. Parser sprawdzono lokalnym testem na przykładowych wpisach zgodnych z formatem ICS PlanWAT: strefa `Europe/Warsaw`, znaki specjalne, filtrowanie wpisów anulowanych i placeholderów oraz identyfikatory. Rzeczywisty fetch należy potwierdzić uruchomieniem GitHub Actions w trybie `dry_run = true`.
