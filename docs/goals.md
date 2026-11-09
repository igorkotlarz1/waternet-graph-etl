# Cele i plan sesji HDiSED

> `/start-session N` czyta tylko sekcję „Sesja N” oraz cele, których dotyczy.
> Checkboxy aktualizuje `/end-session`.

## Cele projektu

### MVP (wymagane przez prowadzącego)
- [ ] **G1. Pipeline ETL**: sieć EPANET → `nodes.csv`, `edges.csv` → PostGIS → Neo4j, uruchamiany jednym poleceniem `hdised run-all`.
- [ ] **G2. Walidacja**: reguły V01–V16 w PostGIS jako testy dbt, bramka jakości, opis reguł w `dbt docs`.
- [ ] **G3. Graf**: idempotentne ładowanie do Neo4j z rekonsyliacją liczności, długości i liczby składowych.
- [ ] **G4. Demonstracja**: zapytania Q1–Q8 w `cypher/`, uruchamiane przez `hdised queries`.
- [ ] **G5. Rezultat**: zbiór wejściowy (czysty i z błędami) i wynikowy w `data/`, dokumentacja reguł.

### Rozszerzenia
- [ ] **G6. Raport błędów**: HTML, CSV i GeoPackage z `validation.issues`.
- [ ] **G7. Ewaluacja walidacji**: precyzja, czułość, F1 na regułę względem ground truth.
- [ ] **G8. Izolacja awarii**: Q7 z syntetycznymi zaworami odcinającymi.
- [ ] **G9. LLM raport**: opis niespójności z weryfikacją liczb.
- [ ] **G10. LLM text→Cypher**: pytania w języku naturalnym, tylko odczyt, ewaluacja na 30 pytaniach.

### Poza zakresem
Airflow, autonaprawa danych przez LLM, symulacja hydrauliczna, interfejs webowy (poza opcjonalnym czatem Streamlit w S15).

---

## Plan sesji

Każda sesja trwa około 1–3 godzin. Kolejność jest wiążąca, bo sesje budują na sobie.

### Sesja 1: Szkielet projektu `[09–15.11]` · G1
- **Cel**: działający szkielet pakietu i CLI, połączenia z bazami.
- **Zakres**: `pyproject.toml` (uv, Python 3.11, ruff, pytest), pakiet `etl/` z `config.py` (pydantic-settings, `.env`), `cli.py` (Typer) z poleceniami-zaślepkami z architektury, polecenie `hdised doctor`, `Makefile`.
- **Kryteria akceptacji**:
  - [ ] `docker compose up -d` stawia PostGIS i Neo4j (healthy).
  - [ ] `uv run hdised doctor` raportuje: PostGIS + wersja PostGIS, schematy `raw/staging/validation/marts`, Neo4j + APOC + GDS.
  - [ ] `uv run hdised --help` pokazuje wszystkie polecenia z `docs/context.md` §3.
  - [ ] `ruff` i `pytest` przechodzą (minimum jeden test configu).
- **Poza zakresem**: logika ETL.

### Sesja 2: Ekstrakcja z WNTR `[09–15.11]` · G1
- **Cel**: `hdised extract --network Net3` zapisuje `data/raw/Net3/nodes.csv` i `edges.csv` w lokalnym układzie.
- **Zakres**: `etl/extract.py`, mapowanie typów EPANET na model z `context.md` §4, sieci wbudowane w WNTR lub plik `.inp` z dysku.
- **Kryteria akceptacji**:
  - [ ] Liczby węzłów i krawędzi zgodne z `WaterNetworkModel.describe()`.
  - [ ] Pompy i zawory są w `edges.csv` z właściwym `edge_type`.
  - [ ] Testy pytest dla mapowania typów i kompletności kolumn.

### Sesja 3: Georeferencja `[09–15.11]` · G1
- **Cel**: sieć w EPSG:2180 z geometrią WKT, gotowa do podglądu w QGIS.
- **Zakres**: `etl/georef.py` (transformacja afiniczna: skala, obrót, przesunięcie; parametry w `data/output/georef.json`), budowa `LINESTRING` z wierzchołków lub prostej, eksport GeoPackage.
- **Kryteria akceptacji**:
  - [ ] Końce każdej rury pokrywają się z jej węzłami (odległość 0).
  - [ ] `ST_Length` geometrii ≈ `length_m` po skalowaniu (raport rozbieżności w logu).
  - [ ] GeoPackage otwiera się w QGIS na podkładzie OSM w zadanej lokalizacji.

### Sesja 4: Generator błędów, część 1 `[16–22.11]` · G5, G7
- **Cel**: framework wstrzykiwania z ground truth i 5 typów błędów.
- **Zakres**: `etl/inject.py` (rejestr typów błędów, `--rate`, `--seed`, `--types`), typy: duplikat węzła, duplikat rekordu, nieciągłość geometrii, niezgodna długość, pętla własna.
- **Kryteria akceptacji**:
  - [ ] Ten sam seed daje identyczny wynik (test).
  - [ ] Każda zmiana ma wiersz w `ground_truth.csv`.
  - [ ] Wynik w `data/injected/<sieć>/<seed>/`.

### Sesja 5: Generator błędów, część 2 `[16–22.11]` · G5, G7, G8
- **Cel**: pozostałe typy błędów i syntetyczne zawory odcinające.
- **Zakres**: rura wisząca, odcięty fragment (usunięcie mostu), przecięcie bez węzła, błędne atrybuty, błędna referencja; opcja `--add-valves`.
- **Kryteria akceptacji**:
  - [ ] Wszystkie 10 typów z `context.md` §6 działa i ma testy.
  - [ ] Usunięty most rzeczywiście tworzy nową składową (sprawdzone w testach).

### Sesja 6: Ładowanie do raw `[16–22.11]` · G1
- **Cel**: `hdised load-raw` ładuje CSV do `raw.nodes` i `raw.edges`.
- **Zakres**: `etl/load_raw.py` (`COPY` przez psycopg, kolumna `run_id`, tabela `raw.runs` z metadanymi przebiegu).
- **Kryteria akceptacji**:
  - [ ] Ponowne ładowanie z nowym `run_id` nie miesza danych przebiegów.
  - [ ] Dane w `raw` są identyczne z CSV (test liczności i sum kontrolnych).

### Sesja 7: dbt staging i reguły V01–V05 `[23.11–06.12]` · G2
- **Cel**: projekt dbt, modele staging, reguły atrybutowe.
- **Zakres**: `dbt/` (profile przez zmienne środowiskowe), `stg_nodes`, `stg_edges` (typy, `ST_GeomFromText`, SRID, `ST_MakeValid`), seed `validation_rules.csv`, makro `in_range`, testy V01–V05 z `store_failures`.
- **Kryteria akceptacji**:
  - [ ] `dbt build` na czystym Net3: 0 naruszeń.
  - [ ] Na danych z błędami testy V01–V05 wykrywają wstrzyknięte błędy.

### Sesja 8: Reguły geometryczne V06–V10 `[23.11–06.12]` · G2
- **Cel**: reguły geometrii (skill `/new-rule`).
- **Kryteria akceptacji**:
  - [ ] Każda reguła ma test dbt, wpis w seedzie i opis w `schema.yml`.
  - [ ] Czysty Net3: 0 naruszeń; dane z błędami: wykryte odpowiadające błędy.

### Sesja 9: Reguły topologiczne i domenowe V11–V16 `[23.11–06.12]` · G2
- **Cel**: topologia i spójność.
- **Zakres**: V11–V16, model `int_components` (składowe z rekurencyjnego CTE), indeksy GiST.
- **Kryteria akceptacji**:
  - [ ] Jak w Sesji 8 dla V11–V16.
  - [ ] `dbt build` na Net3 trwa < 60 s.

### Sesja 10: Bramka jakości, marts i raport `[23.11–06.12]` · G2, G6
- **Cel**: `validation.issues`, `validation.quarantine`, `marts.graph_nodes/graph_edges`, `hdised report`.
- **Zakres**: model łączący wyniki testów w `issues`, logika bramki, `etl/report.py` (HTML z Jinja2, CSV, GeoPackage).
- **Kryteria akceptacji**:
  - [ ] Obiekty z ERROR nie występują w `marts`.
  - [ ] Raport HTML ma podsumowanie na regułę i listę obiektów; GeoPackage otwiera się w QGIS.

### Sesja 11: Ładowanie do Neo4j `[07–13.12]` · G3
- **Cel**: `hdised load-graph` z rekonsyliacją.
- **Zakres**: `etl/load_graph.py` (constraints, partie po 1000, `UNWIND`+`MERGE`, etykiety typu, usuwanie obiektów spoza bieżącego `run_id`), rekonsyliacja.
- **Kryteria akceptacji**:
  - [ ] Dwukrotne uruchomienie daje identyczny graf (test idempotencji).
  - [ ] Rekonsyliacja: liczności, suma `length_m`, liczba składowych zgodne z PostGIS; rozbieżność = kod wyjścia ≠ 0.

### Sesja 12: Zapytania Q1–Q8 `[07–13.12]` · G4, G8
- **Cel**: `cypher/q1..q8.cypher` i `hdised queries` z wynikami w terminalu i w `reports/queries.md`.
- **Kryteria akceptacji**:
  - [ ] Każde zapytanie wykonuje się na Net3 bez błędu i ma opis „co dowodzi”.
  - [ ] Q6 = liczba składowych z V15; Q7 zwraca niepusty zestaw zaworów na danych z `--add-valves`.

### Sesja 13: Ewaluacja i run-all `[14–20.12]` · G1, G7
- **Cel**: `hdised evaluate`, `hdised run-all`, test end-to-end.
- **Kryteria akceptacji**:
  - [ ] Tabela precyzji, czułości i F1 na regułę w `reports/evaluation.md`.
  - [ ] `run-all` na czystym i zepsutym Net3 przechodzi od początku do końca.
  - [ ] Test e2e w pytest (oznaczony `@pytest.mark.e2e`).

### Sesja 14: LLM, raport niespójności `[21–31.12]` · G9
- **Zakres**: `etl/llm/client.py` (Ollama HTTP), `etl/llm/report.py`, weryfikator liczb i ID.
- **Kryteria akceptacji**:
  - [ ] Raport po polsku dla danych z błędami; weryfikator odrzuca tekst z liczbą spoza danych (test z atrapą modelu).

### Sesja 15: LLM, text→Cypher `[21–31.12]` · G10
- **Zakres**: `etl/llm/text2cypher.py`, `hdised ask`, zabezpieczenia z `context.md` §8, zbiór 30 pytań w `tests/llm/questions.yaml`, opcjonalnie czat Streamlit.
- **Kryteria akceptacji**:
  - [ ] Zapytanie z klauzulą zapisu jest zawsze odrzucane (test).
  - [ ] Execution accuracy i średni czas odpowiedzi w `reports/llm_eval.md`.

### Sesja 16: Dokumentacja i oddanie `[21–31.12]` · G5
- **Zakres**: `dbt docs generate`, README końcowe, przykładowe zbiory w `data/`, aktualizacja `docs/architektura.html`, przegląd ADR.
- **Kryteria akceptacji**:
  - [ ] Świeży klon + instrukcja z README = działający pipeline.
  - [ ] Wszystkie cele G1–G5 odhaczone.
