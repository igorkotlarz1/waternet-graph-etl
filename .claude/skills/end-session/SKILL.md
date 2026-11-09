---
name: end-session
description: Zamyka bieżącą sesję projektu HDiSED. Weryfikuje kryteria akceptacji, uruchamia testy, aktualizuje progress.md, goals.md i decisions.md, tworzy commit i wskazuje następny krok. Użycie /end-session.
disable-model-invocation: true
---

# Zamknięcie sesji

Sesja kończy się stanem, z którego następna (z pustym kontekstem) może ruszyć bez dopytywania.

## 1. Ustal sesję
Numer z nazwy gałęzi `session/NN-...` (`git branch --show-current`). Jeśli gałąź nie pasuje, zapytaj użytkownika.

## 2. Sprawdzenia jakości
Uruchom i pokaż wynik w skrócie:
```bash
uv run ruff check . && uv run ruff format --check .
uv run pytest -q -m "not e2e"
```
Jeśli sesja zmieniała `dbt/`: `cd dbt && uv run dbt build`.
Jeśli sesja zmieniała ładowanie do Neo4j lub `cypher/`: uruchom odpowiednie polecenie `hdised`.
Nie ukrywaj błędów. Niezaliczony test zostaje opisany w dzienniku jako znany problem, a nie wyłączony.

## 3. Kryteria akceptacji
Przejdź po kryteriach z sekcji „Sesja N” w `docs/goals.md`. Każde oznacz:
- `[x]` spełnione, z dowodem (polecenie, wynik, test),
- `[ ]` niespełnione, z powodem.
Odhacz w `goals.md` tylko spełnione. Jeśli wszystkie kryteria sesji są spełnione i cel G jest w całości zrealizowany, odhacz też cel G.

## 4. Aktualizacja dokumentacji
- `docs/progress.md`:
  - tabela statusu: sesja N → „zrobiona” albo „częściowo”, data; dodaj wiersz dla sesji N+1 jako „do zrobienia”, jeśli go nie ma,
  - nowy wpis na górze dziennika w formacie:
    ```
    ### Sesja N: <tytuł> (DD.MM.RRRR)
    - Zrobione: ...
    - Niezrobione / znane problemy: ...
    - Decyzje: ADR-xxx albo „brak”
    - Pliki kluczowe: ...
    - Następny krok: ...
    ```
  - nowe pomysły spoza zakresu dopisz do „Na później”.
- `docs/decisions.md`: jeśli w sesji zapadła decyzja architektoniczna, dopisz ADR.
- `docs/context.md`: zaktualizuj tylko wtedy, gdy zmienił się model danych, katalog reguł lub interfejs CLI.
- Nie przepisuj historii dziennika.

## 5. Commit
- Pokaż `git status` i `git diff --stat`.
- Commit w formacie Conventional Commits z numerem sesji, np. `feat(s07): modele staging i reguły V01–V05`. Kilka logicznych commitów jest w porządku.
- Nie wypychaj (`git push`) i nie merguj bez wyraźnej prośby użytkownika. Zaproponuj: `git push -u origin session/NN-...` i merge do `main`.

## 6. Podsumowanie dla użytkownika
Krótko po polsku: co zrobione, co nie, wynik testów, numer i cel następnej sesji. Zaproponuj `/clear` przed `/start-session N+1`, żeby następna sesja zaczęła z czystym kontekstem.
