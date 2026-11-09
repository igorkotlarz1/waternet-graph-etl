---
name: start-session
description: Rozpoczyna numerowaną sesję pracy nad projektem HDiSED. Ładuje tylko kontekst potrzebny dla tej sesji, przygotowuje gałąź i przedstawia plan do akceptacji. Użycie /start-session <nr>.
argument-hint: "<numer sesji>"
disable-model-invocation: true
---

# Start sesji $ARGUMENTS

Celem jest wąski, przewidywalny start: jedna sesja, jeden cel z `docs/goals.md`, plan zaakceptowany przed kodem.

## 1. Ustal numer sesji
- Numer to `$ARGUMENTS`. Jeśli pusty, weź pierwszą sesję ze stanem „do zrobienia” z tabeli w `docs/progress.md` i potwierdź ją z użytkownikiem.
- Jeśli poprzednia sesja nie ma wpisu w dzienniku `docs/progress.md`, zapytaj, czy zamknąć ją najpierw przez `/end-session`.

## 2. Wczytaj tylko potrzebny kontekst
Czytaj w tej kolejności i nic ponad to, chyba że plan tego wymaga:
1. `docs/goals.md`: **tylko** sekcja „Sesja N” i cele G, do których się odwołuje.
2. `docs/progress.md`: tabela statusu, „Na później” i **ostatni** wpis dziennika.
3. `docs/decisions.md`: tylko nagłówki ADR (pełną treść tylko gdy sesja dotyka danego tematu).
4. `docs/context.md`: tylko sekcje wskazane przez zakres sesji (np. §4 model danych dla ładowania, §5 dla reguł).
5. Kod: tylko pliki, które sesja zmienia, oraz ich bezpośrednie zależności.

Nie czytaj `docs/architektura.html` (to wersja dla prowadzącego, treść jest w `context.md`).

## 3. Sprawdź stan repozytorium i środowiska
```bash
git status --short && git log --oneline -5
docker compose ps
```
- Brudne drzewo robocze: pokaż zmiany i zapytaj, co z nimi zrobić. Nie commituj cudzych zmian samodzielnie.
- Utwórz gałąź z `main`: `git switch main && git pull --ff-only && git switch -c session/NN-krotki-opis` (NN dwucyfrowo).
- Jeśli sesja potrzebuje baz, a kontenery nie działają, poproś o `docker compose up -d` albo uruchom je sam, jeśli masz zgodę.

## 4. Przedstaw plan i czekaj na akceptację
Wypisz krótko (po polsku):
- **Cel sesji** jednym zdaniem.
- **Kryteria akceptacji** skopiowane z `goals.md` jako lista do odhaczenia.
- **Plan**: maksymalnie 5 kroków, przy każdym pliki do utworzenia lub zmiany.
- **Poza zakresem**: co świadomie pomijasz.
- **Ryzyka lub pytania**, jeśli są.

Nie pisz kodu, dopóki użytkownik nie zaakceptuje planu.

## Zasady na czas sesji
- Trzymaj się niezmienników z `CLAUDE.md`. Jeśli zadanie wymaga ich złamania, zatrzymaj się i zaproponuj ADR w `docs/decisions.md`.
- Pomysły spoza zakresu dopisuj do „Na później” w `docs/progress.md`, nie realizuj.
- Nowa zależność w `pyproject.toml` tylko za zgodą użytkownika.
- Po każdym kroku planu uruchom odpowiednie szybkie sprawdzenie (pytest dla zmienionego modułu, `dbt build -s <model>+`, `ruff check`).
- Gdy kontekst robi się długi albo zadanie rozrasta się ponad plan, zaproponuj zamknięcie sesji (`/end-session`) i kontynuację w następnej.
