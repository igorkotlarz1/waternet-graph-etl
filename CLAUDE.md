# HDiSED – ETL sieci wodociągowej do grafu

Projekt zaliczeniowy z przedmiotu **HDiSED** (Hurtownie Danych i Systemy Eksploracji Danych), Projekt 4.
Pipeline: sieci EPANET (WNTR) → PostGIS + dbt (walidacja) → Neo4j (graf) → Cypher, GDS, lokalny LLM.

## Jak pracujemy

- Praca odbywa się w **numerowanych sesjach**. Zaczynamy `/start-session <nr>`, kończymy `/end-session`.
- Plan sesji, kryteria akceptacji i zakres są w `docs/goals.md`. Stan prac jest w `docs/progress.md`.
- Pełny kontekst domeny i architektury jest w `docs/context.md`. Czytaj tylko sekcje potrzebne w danej sesji.
- Jedna sesja = jeden cel z `goals.md`. Rzeczy spoza zakresu sesji zapisuj w `docs/progress.md` jako „Na później”, nie realizuj ich.
- Przed pisaniem kodu przedstaw plan (maks. 5 kroków) i poczekaj na akceptację.

## Niezmienniki architektury (nie zmieniaj bez nowego ADR w `docs/decisions.md`)

1. Stos jest zamknięty: Python 3.11, PostgreSQL 16 + PostGIS 3.4, dbt-core 1.11, Neo4j 5.26 (APOC, GDS), Ollama. **Bez Airflow.**
2. Rury, pompy i zawory to **krawędzie** (`:PIPE`, `:PUMP`, `:VALVE`); węzły to `:Node:Junction|Tank|Reservoir`.
3. Walidacja odbywa się **w PostGIS, przed Neo4j**. Do grafu trafia tylko schemat `marts`.
4. Każda reguła walidacji ma ID `Vxx`, poziom `ERROR`/`WARNING` i jest testem dbt. Katalog: `dbt/seeds/validation_rules.csv`.
5. Surowe dane w schemacie `raw` są niezmieniane. Wszystkie transformacje idą przez dbt.
6. Ładowanie do Neo4j jest idempotentne (`MERGE` po `id`) i kończy się rekonsyliacją z PostGIS.
7. LLM **nie wykrywa i nie zmienia** danych. Opisuje wyniki walidacji i generuje Cypher tylko do odczytu.
8. Układ docelowy EPSG:2180, tolerancje w metrach.
9. Nowa zależność w `pyproject.toml` wymaga zgody użytkownika.

## Konwencje

- Kod, nazwy tabel i kolumn po angielsku; komentarze, dokumentacja i komunikaty CLI po polsku.
- Nazwa przedmiotu w dokumentach: zawsze „HDiSED”.
- Commity: Conventional Commits z numerem sesji, np. `feat(s04): wstrzykiwanie duplikatów węzłów`.
- Gałąź na sesję: `session/NN-krotki-opis`, merge do `main` po `/end-session`.

## Polecenia

```bash
docker compose up -d                 # PostGIS + Neo4j
uv sync                              # zależności Pythona
uv run hdised doctor                 # sprawdzenie połączeń
uv run hdised run-all --network Net3 # cały pipeline
uv run pytest -q                     # testy
uv run ruff check . && uv run ruff format --check .
cd dbt && uv run dbt build           # modele + testy walidacyjne
```

## Mapa repozytorium

`etl/` kod Python (pakiet + CLI `hdised`) · `dbt/` modele i reguły walidacji · `cypher/` zapytania Q1–Q8 ·
`tests/` pytest · `data/` dane wejściowe i wynikowe · `reports/` raporty walidacji · `docs/` dokumentacja i plan.
