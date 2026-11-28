# Codzienny plan WAT na Discordzie

Ten dodatek jest niezależny od `sync.py` i istniejącego webhooka powiadomień o zmianach.

## Instalacja

1. Skopiuj `daily_plan.py` do głównego katalogu repozytorium (obok `sync.py`).
2. Skopiuj `.github/workflows/daily-plan.yml` do `.github/workflows/daily-plan.yml` w repozytorium.
3. W GitHub: **Settings → Secrets and variables → Actions → New repository secret**.
4. Utwórz sekret o dokładnej nazwie `DISCORD_DAILY_WEBHOOK_URL` i wklej URL webhooka nowego kanału Discord.
5. Zacommituj i wypchnij oba pliki.

## Harmonogram

Raport jest wysyłany raz dziennie w oknie 05:00-06:59 czasu `Europe/Warsaw`. GitHub Actions ponawia próbę co 15 minut w przedziale UTC obejmującym to okno zarówno zimą, jak i latem. Po udanej wysyłce data jest zapisywana w `state/daily_plan_sent.json`, aby kolejne uruchomienia nie wysyłały duplikatu. GitHub Actions może opóźnić harmonogram, więc konkretnej minuty nie da się zagwarantować, ale ponawianie prób zwiększa szansę dostarczenia przed 07:00.

## Wygląd wiadomości

Raport używa Discord Embed z trzema kolumnami: **Godzina**, **Przedmiot / typ**, **Sala**. Zajęcia są sortowane chronologicznie. Przy długim planie wiadomość jest dzielona na strony. Gdy danego dnia nie ma zajęć, wysyłany jest komunikat „Dzisiaj masz wolne!”.

## Test ręczny

W zakładce **Actions → Daily WAT Plan to Discord → Run workflow** wybierz profil `pawel`. Pozostaw `dry_run = true`, aby zobaczyć przygotowaną wiadomość w logu bez wysyłania jej na Discord.

Aby przetestować faktyczną wysyłkę, uruchom ponownie z `dry_run = false`. Przy uruchomieniu ręcznym skrypt pomija kontrolę godziny 06:00.

## Uwaga

Źródłem zajęć jest PlanWAT (`SCRAPER_MODE=planwat`). W tym feedzie nazwiska prowadzących nie są publikowane, więc dzienny raport nie zawiera prowadzących. Pozostałe alerty nadal korzystają ze starego sekretu `DISCORD_WEBHOOK_URL`.
