# Decyzje architektoniczne (ADR)

> Zmiana niezmiennika z `CLAUDE.md` wymaga nowego wpisu tutaj **przed** zmianą kodu.
> Format: kontekst, decyzja, konsekwencje. Status: przyjęta / zastąpiona przez ADR-xxx.

### ADR-001: Rury, pompy i zawory jako krawędzie · przyjęta
- Kontekst: artykuł Gorawskiego i Grochli modeluje infrastrukturę liniową jako krawędzie; EPANET traktuje pompy i zawory jako połączenia.
- Decyzja: `[:PIPE]`, `[:PUMP]`, `[:VALVE]` między `:Node`.
- Konsekwencje: proste najkrótsze ścieżki; izolacja awarii jako podgraf po `PIPE` ograniczony `VALVE`/`PUMP`.

### ADR-002: Walidacja w PostGIS przed ładowaniem do grafu · przyjęta
- Kontekst: predykaty przestrzenne są natywne w PostGIS, Neo4j przechowuje topologię.
- Decyzja: Neo4j ładowany wyłącznie ze schematu `marts`.
- Konsekwencje: graf zawsze przechodzi bramkę jakości; analizy grafowe nie muszą obsługiwać błędów danych.

### ADR-003: Reguły walidacji jako testy dbt · przyjęta
- Decyzja: każda reguła `Vxx` to test dbt z `store_failures`, katalog w seedzie `validation_rules.csv`.
- Konsekwencje: dokumentacja reguł z `dbt docs`; dbt-core 1.11 w tym samym venv co pipeline.

### ADR-004: Orkiestracja przez CLI, bez Airflow · przyjęta
- Kontekst: projekt o średniej trudności, realizacja jednoosobowa, ograniczony RAM laptopa.
- Decyzja: CLI Typer `hdised` z poleceniem `run-all`. Airflow jako kierunek rozwoju poza zakresem.

### ADR-005: Georeferencja do EPSG:2180 · przyjęta
- Kontekst: współrzędne EPANET są umowne.
- Decyzja: transformacja afiniczna do PUWG 1992, parametry zapisane w `georef.json`.
- Konsekwencje: tolerancje w metrach, podgląd w QGIS na OSM.

### ADR-006: LLM tylko do opisu i odczytu · przyjęta
- Decyzja: LLM nie wykrywa i nie naprawia danych; generuje raport z danych walidacji i Cypher tylko do odczytu.
- Konsekwencje: brak ryzyka uszkodzenia grafu; autonaprawa poza zakresem.

### ADR-007: Środowisko WSL2 + Docker Desktop + uv · przyjęta
- Decyzja: repozytorium w systemie plików WSL (`~/projects/waternet-graph-etl`), bazy w Docker Desktop z integracją WSL, Python przez `uv`, Ollama natywnie na Windows.
- Konsekwencje: szybki I/O i bind mounty, identyczne ścieżki jak w Linuksie, GPU dla LLM bez konfiguracji CUDA w Dockerze.

### ADR-008: Język kodu i dokumentacji · przyjęta
- Decyzja: identyfikatory w kodzie i bazach po angielsku; dokumentacja, komentarze i komunikaty CLI po polsku; nazwa przedmiotu „HDiSED”.
