# Kontekst projektu HDiSED

> Dokument referencyjny. Czytaj sekcje potrzebne w bieżącej sesji, nie całość.
> Wersja wizualna architektury: `docs/architektura.html`.

## 1. Przedmiot i zadanie

- Przedmiot: **HDiSED**, Hurtownie Danych i Systemy Eksploracji Danych. Projekt 4, trudność średnia, realizacja jednoosobowa.
- Temat prowadzącego: „ETL: import danych CSV lub GIS do grafu infrastruktury liniowej”.
- Zakres minimalny: dwa zbiory wejściowe (obiekty punktowe i połączenia liniowe), sprawdzenie topologii, wykrycie podstawowych błędów, załadowanie wyniku do bazy grafowej.
- Rezultat: pipeline ETL, opis reguł walidacji, przykładowy zbiór wejściowy i wynikowy, zapytania pokazujące poprawność importu.
- Rozszerzenie opcjonalne: automatyczne raportowanie błędów (duplikaty, odcięte komponenty, nieciągłości geometrii).
- Podstawa teoretyczna: Gorawski M., Grochla K., *Graph representation of linear infrastructure in Smart City IoT systems*. Obiekty punktowe to wierzchołki, odcinki liniowe to krawędzie.
- Termin: przed 1 stycznia 2027.

## 2. Domena: sieć wodociągowa w EPANET

| Termin EPANET | Znaczenie | W projekcie |
|---|---|---|
| Junction | węzeł sieci, punkt poboru | `:Node:Junction` |
| Tank | zbiornik wyrównawczy | `:Node:Tank` (źródło zasilania) |
| Reservoir | ujęcie, zbiornik o stałym poziomie | `:Node:Reservoir` (źródło zasilania) |
| Pipe | rura | `[:PIPE]` |
| Pump | pompa (w EPANET to połączenie) | `[:PUMP]` |
| Valve | zawór (w EPANET to połączenie) | `[:VALVE]` |
| Status | OPEN / CLOSED / CV (zwrotny) | atrybut krawędzi |

- Źródło danych: biblioteka **WNTR** (`wntr.network.WaterNetworkModel`), sieci akademickie: **Net3** (około 100 węzłów, do developmentu), większa sieć do demo (KY lub L-Town, do ustalenia).
- Współrzędne w `.inp` są w umownym układzie lokalnym. Etap `georef` przenosi je transformacją afiniczną do **EPSG:2180** (PUWG 1992). Parametry transformacji są zapisywane w `data/output/georef.json`.
- Brak `[VERTICES]` w `.inp` oznacza prostą linię między węzłami.

## 3. Architektura

```
.inp ─► extract ─► georef ─► inject ─► CSV ─► raw ─► staging ─► validation ─► bramka ─► marts ─► Neo4j ─► Cypher / GDS / LLM
        (Python, WNTR)        (błędy +              (PostGIS + dbt)                         (loader +
                               ground truth)                                                 rekonsyliacja)
```

| Warstwa | Odpowiedzialność | Lokalizacja |
|---|---|---|
| Ekstrakcja | WNTR → DataFrame, georeferencja, zapis CSV/GeoPackage | `etl/extract.py`, `etl/georef.py` |
| Generator błędów | wstrzykiwanie błędów, `ground_truth.csv` | `etl/inject.py` |
| Load raw | `COPY` do schematu `raw`, kolumna `run_id` | `etl/load_raw.py` |
| Transformacje | staging, issues, quarantine, marts | `dbt/models/` |
| Walidacja | reguły V01–V16 jako testy dbt | `dbt/tests/`, `dbt/macros/` |
| Raport | HTML, CSV, GeoPackage z błędami | `etl/report.py` |
| Graf | constraints, `UNWIND`+`MERGE`, rekonsyliacja | `etl/load_graph.py` |
| Analityka | zapytania Q1–Q8 | `cypher/` |
| Ewaluacja | precyzja/czułość reguł vs ground truth | `etl/evaluate.py` |
| LLM | raport niespójności, text→Cypher | `etl/llm/` |
| Orkiestracja | CLI Typer `hdised` | `etl/cli.py` |

Schematy PostGIS: `raw` (dane bez zmian) → `staging` (typy, SRID, `ST_MakeValid`) → `validation` (`issues`, `quarantine`) → `marts` (`graph_nodes`, `graph_edges`).

## 4. Model danych

### nodes.csv
`node_id` text PK · `node_type` JUNCTION|TANK|RESERVOIR · `elevation_m` numeric · `base_demand_lps` numeric · `geom_wkt` POINT (2180)

### edges.csv
`edge_id` text PK · `edge_type` PIPE|PUMP|VALVE · `from_node`, `to_node` text FK · `length_m` · `diameter_mm` · `roughness` · `status` OPEN|CLOSED|CV · `valve_type` (null dla rur) · `geom_wkt` LINESTRING (2180)

### Graf Neo4j
- `(:Node:Junction|Tank|Reservoir {id, elevation_m, base_demand_lps, location: point({x, y, crs:'cartesian'}), run_id, has_warning})`
- `[:PIPE {id, length_m, diameter_mm, roughness, status, geom_wkt, run_id, has_warning}]`, `[:PUMP {id, status, ...}]`, `[:VALVE {id, valve_type, status, ...}]`
- Kierunek krawędzi = kierunek referencyjny z EPANET. Analizy traktują graf jako nieskierowany.
- Constraint: `FOR (n:Node) REQUIRE n.id IS UNIQUE`; indeksy na `id` krawędzi.

### validation.issues
`run_id, rule_id, severity, object_type, object_id, details jsonb, geom`

## 5. Katalog reguł walidacji

| ID | Reguła | Implementacja | Ważność |
|---|---|---|---|
| V01 | unikalne ID węzłów i krawędzi | `unique` | ERROR |
| V02 | wymagane pola niepuste | `not_null` | ERROR |
| V03 | typ ze słownika | `accepted_values` | ERROR |
| V04 | wartości w zakresie (DN 20–2000 mm, długość > 0, chropowatość 50–150) | makro `in_range` | ERROR |
| V05 | węzły końcowe istnieją | `relationships` | ERROR |
| V06 | geometria poprawna, niepusta, typ, SRID 2180 | `ST_IsValid`, `ST_IsEmpty`, `ST_SRID` | ERROR |
| V07 | końce rury pokrywają się z węzłami | `ST_Distance(ST_StartPoint/EndPoint)`; ≤ 0,5 m przyciągnij, > 0,5 m błąd | WARNING/ERROR |
| V08 | długość atrybutowa vs geometryczna ±10% | `ST_Length` | WARNING |
| V09 | brak zduplikowanych węzłów | `ST_ClusterDBSCAN(eps 0.1, minpoints 2)` | WARNING |
| V10 | brak zdublowanych rur między tą samą parą | para nieuporządkowana + `ST_HausdorffDistance` | WARNING |
| V11 | brak pętli własnych | `from_node = to_node` | ERROR |
| V12 | brak węzłów izolowanych | anty-złączenie | WARNING |
| V13 | brak rur wiszących | `ST_DWithin(ST_EndPoint, inna_rura, 1.0)` bez wspólnego węzła | WARNING |
| V14 | przecięcia rur bez węzła | `ST_Crosses` + GiST | WARNING |
| V15 | każda składowa ma źródło zasilania | rekurencyjne CTE składowych | ERROR |
| V16 | rzędne bez wartości odstających | odchylenie od mediany sąsiadów > 3 MAD | WARNING |

Bramka jakości: obiekt z `ERROR` → `validation.quarantine`, nie trafia do `marts`. `WARNING` → ładowany z `has_warning = true`.

## 6. Generator błędów

Parametry: `--rate` (odsetek obiektów), `--seed`, `--types`. Każda zmiana → wiersz w `ground_truth.csv` (`object_type, object_id, error_type, expected_rule`).

| Błąd | Sposób | Reguła |
|---|---|---|
| duplikat węzła | kopia z nowym ID przesunięta < 0,1 m | V09 |
| duplikat rekordu | powtórzony wiersz z tym samym ID | V01 |
| nieciągłość geometrii | koniec rury przesunięty o 0,5–5 m | V07 |
| rura wisząca | skrócenie rury przed węzłem | V13 |
| odcięty fragment | usunięcie krawędzi mostowej | V15 |
| niezgodna długość | `length_m` × 0,5 lub × 3 | V08 |
| przecięcie bez węzła | dodana rura krzyżująca | V14 |
| błędne atrybuty | ujemna średnica, nieznany typ, pusty `to_node` | V02–V04 |
| błędna referencja | `to_node` do nieistniejącego węzła | V05 |
| pętla własna | `from_node = to_node` | V11 |

Ewaluacja: precyzja, czułość i F1 na regułę. Czysta sieć = test fałszywych alarmów (0 błędów ERROR).

## 7. Zapytania demonstracyjne (Q1–Q8)

Q1 liczności węzłów/krawędzi i suma długości · Q2 brak węzłów izolowanych · Q3 sąsiedztwo węzła · Q4 projekcja GDS `siec` (nieskierowana, waga `length_m`, domyślnie 0 dla pomp i zaworów) · Q5 Dijkstra od źródła do odbiorcy · Q6 WCC = liczba składowych z V15 · Q7 izolacja awarii (`apoc.path.subgraphNodes` po `PIPE`, zawory/pompy na granicy) · Q8 betweenness, top 10.

## 8. Warstwa LLM

- Ollama + `qwen2.5-coder:7b` (około 5 GB VRAM), uruchamiana natywnie na Windows (PC z RTX 2070).
- **Raport**: wejście to zagregowany JSON z `validation.issues`; wyjście to raport po polsku. Każda liczba i ID w tekście jest weryfikowane względem JSON.
- **Text→Cypher**: kontekst ze schematu (`apoc.meta.schema`) + przykłady few-shot; `EXPLAIN` przed wykonaniem, sesja `READ`, blokada klauzul zapisu, automatyczny `LIMIT`, timeout. Ewaluacja: 30 pytań z zapytaniami wzorcowymi, execution accuracy.

## 9. Środowisko

- Windows + **WSL2 (Ubuntu 24.04)**, repozytorium w systemie plików Linuksa (`~/projects/waternet-graph-etl`), nie w `/mnt/c`.
- Docker Desktop z integracją WSL. Python przez `uv`. Claude Code uruchamiany w WSL.
- Laptop: CPU, 8–16 GB RAM, tylko PostGIS + Neo4j. PC: RTX 2070 8 GB, 16 GB RAM, pełny stos z LLM.
