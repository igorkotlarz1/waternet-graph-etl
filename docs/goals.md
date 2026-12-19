# HDiSED goals and session plan

> `/start-session N` reads only the "Session N" section and the goals it refers to.
> Checkboxes are updated by `/end-session`.

## Project goals

### MVP (required by the instructor)
- [ ] **G1. ETL pipeline**: EPANET network → `nodes.csv`, `edges.csv` → PostGIS → Neo4j, run with a single `hdised run-all` command.
- [ ] **G2. Validation**: rules V01–V16 in PostGIS as dbt tests, quality gate, rule descriptions in `dbt docs`.
- [ ] **G3. Graph**: idempotent load into Neo4j with reconciliation of counts, lengths and number of components.
- [ ] **G4. Demonstration**: queries Q1–Q8 in `cypher/`, run via `hdised queries`.
- [ ] **G5. Deliverables**: input datasets (clean and with errors) and output dataset in `data/`, rule documentation.

### Extensions
- [ ] **G6. Error report**: HTML, CSV and GeoPackage built from `validation.issues`.
- [ ] **G7. Validation evaluation**: precision, recall and F1 per rule against ground truth.
- [ ] **G8. Failure isolation**: Q7 with synthetic isolation valves.
- [ ] **G9. LLM report**: description of inconsistencies with number verification.
- [ ] **G10. LLM text→Cypher**: natural-language questions, read-only, evaluated on 30 questions.

### Out of scope
Airflow, automatic data repair by the LLM, hydraulic simulation, web UI (except the optional Streamlit chat in S15).

---

## Session plan

Each session takes about 1–3 hours. The order is binding because sessions build on each other.

### Session 1: Project skeleton `[Nov 9–15]` · G1
- **Goal**: working package and CLI skeleton, database connectivity.
- **Scope**: `pyproject.toml` (uv, Python 3.11, ruff, pytest), `etl/` package with `config.py` (pydantic-settings, `.env`), `cli.py` (Typer) with stub commands from the architecture, `hdised doctor` command, `Makefile`.
- **Acceptance criteria**:
  - [x] `docker compose up -d` brings PostGIS and Neo4j up (healthy).
  - [x] `uv run hdised doctor` reports: PostGIS + PostGIS version, schemas `raw/staging/validation/marts`, Neo4j + APOC + GDS.
  - [x] `uv run hdised --help` lists all commands from `docs/context.md` §3.
  - [x] `ruff` and `pytest` pass (at least one config test).
- **Out of scope**: ETL logic.

### Session 2: Extraction from WNTR `[Nov 9–15]` · G1
- **Goal**: `hdised extract --network Net3` writes `data/raw/Net3/nodes.csv` and `edges.csv` in local coordinates.
- **Scope**: `etl/extract.py`, mapping EPANET types to the model in `context.md` §4, networks bundled with WNTR or an `.inp` file from disk.
- **Acceptance criteria**:
  - [x] Node and edge counts match `WaterNetworkModel.describe()`.
  - [x] Pumps and valves are in `edges.csv` with the correct `edge_type`.
  - [x] pytest tests for type mapping and column completeness.

### Session 3: Georeferencing `[Nov 9–15]` · G1
- **Goal**: network in EPSG:2180 with WKT geometry, ready for QGIS.
- **Scope**: `etl/georef.py` (affine transform: scale, rotation, offset; parameters in `data/output/georef.json`), `LINESTRING` from vertices or a straight line, GeoPackage export.
- **Acceptance criteria**:
  - [x] Every pipe's endpoints coincide with its nodes (distance 0).
  - [x] Geometric `ST_Length` ≈ `length_m` after scaling (discrepancies reported in the log).
  - [ ] The GeoPackage opens in QGIS on an OSM basemap at the chosen location.

### Session 4: Error injector, part 1 `[Nov 16–22]` · G5, G7
- **Goal**: injection framework with ground truth and 5 error types.
- **Scope**: `etl/inject.py` (error type registry, `--rate`, `--seed`, `--types`), types: duplicate node, duplicate record, geometry gap, length mismatch, self-loop.
- **Acceptance criteria**:
  - [x] The same seed produces an identical result (test).
  - [x] Every change has a row in `ground_truth.csv`.
  - [x] Output in `data/injected/<network>/<seed>/`.

### Session 5: Error injector, part 2 `[Nov 16–22]` · G5, G7, G8
- **Goal**: remaining error types and synthetic isolation valves.
- **Scope**: dangling pipe, disconnected fragment (bridge removal), crossing without a node, invalid attributes, broken reference; `--add-valves` option.
- **Acceptance criteria**:
  - [x] All 10 types from `context.md` §6 work and have tests.
  - [x] A removed bridge really creates a new component (verified in tests).

### Session 6: Raw load `[Nov 16–22]` · G1
- **Goal**: `hdised load-raw` loads CSVs into `raw.nodes` and `raw.edges`.
- **Scope**: `etl/load_raw.py` (`COPY` via psycopg, `run_id` column, `raw.runs` table with run metadata).
- **Acceptance criteria**:
  - [x] Reloading with a new `run_id` does not mix data from different runs.
  - [x] Data in `raw` is identical to the CSVs (count and checksum test).

### Session 7: dbt staging and rules V01–V05 `[Nov 23 – Dec 6]` · G2
- **Goal**: dbt project, staging models, attribute rules.
- **Scope**: `dbt/` (profile via environment variables), `stg_nodes`, `stg_edges` (types, `ST_GeomFromText`, SRID, `ST_MakeValid`), `validation_rules.csv` seed, `in_range` macro, tests V01–V05 with `store_failures`.
- **Acceptance criteria**:
  - [x] `dbt build` on clean Net3: 0 violations.
  - [x] On data with errors, tests V01–V05 detect the injected errors.

### Session 8: Geometry rules V06–V10 `[Nov 23 – Dec 6]` · G2
- **Goal**: geometry rules (`/new-rule` skill).
- **Acceptance criteria**:
  - [x] Every rule has a dbt test, a seed entry and a description in `schema.yml`.
  - [x] Clean Net3: 0 violations; data with errors: matching errors detected.

### Session 9: Topology and domain rules V11–V16 `[Nov 23 – Dec 6]` · G2
- **Goal**: topology and connectivity.
- **Scope**: V11–V16, `int_components` model (components from a recursive CTE), GiST indexes.
- **Acceptance criteria**:
  - [x] As in Session 8 for V11–V16.
  - [x] `dbt build` on Net3 takes < 60 s.

### Session 10: Quality gate, marts and report `[Nov 23 – Dec 6]` · G2, G6
- **Goal**: `validation.issues`, `validation.quarantine`, `marts.graph_nodes/graph_edges`, `hdised report`.
- **Scope**: model combining test results into `issues`, gate logic, `etl/report.py` (HTML via Jinja2, CSV, GeoPackage).
- **Acceptance criteria**:
  - [x] Objects with an ERROR do not appear in `marts`.
  - [x] The HTML report has a per-rule summary and an object list; the GeoPackage opens in QGIS (layers, CRS and counts checked with pyogrio; opening in QGIS left to Igor).

### Session 11: Neo4j load `[Dec 7–13]` · G3
- **Goal**: `hdised load-graph` with reconciliation.
- **Scope**: `etl/load_graph.py` (constraints, batches of 1000, `UNWIND`+`MERGE`, type labels, removal of objects outside the current `run_id`), reconciliation.
- **Acceptance criteria**:
  - [x] Running twice yields an identical graph (idempotency test).
  - [x] Reconciliation: counts, total `length_m` and number of components match PostGIS; a mismatch exits with a non-zero code.

### Session 12: Queries Q1–Q8 `[Dec 7–13]` · G4, G8
- **Goal**: `cypher/q1..q8.cypher` and `hdised queries` printing results to the terminal and to `reports/queries.md`.
- **Acceptance criteria**:
  - [x] Every query runs on Net3 without errors and has a "what it proves" description.
  - [x] Q6 = component count from V15; Q7 returns a non-empty set of valves on data built with `--add-valves`.

### Session 13: Evaluation and run-all `[Dec 14–20]` · G1, G7
- **Goal**: `hdised evaluate`, `hdised run-all`, end-to-end test.
- **Acceptance criteria**:
  - [x] Precision, recall and F1 per rule in `reports/evaluation.md`.
  - [x] `run-all` on clean and corrupted Net3 completes end to end.
  - [x] e2e test in pytest (marked `@pytest.mark.e2e`).

### Session 14: LLM inconsistency report `[Dec 21–31]` · G9
- **Scope**: `etl/llm/client.py` (Ollama HTTP), `etl/llm/report.py`, number and ID verifier.
- **Acceptance criteria**:
  - [ ] Report generated for data with errors; the verifier rejects text containing a number not present in the data (test with a fake model).

### Session 15: LLM text→Cypher `[Dec 21–31]` · G10
- **Scope**: `etl/llm/text2cypher.py`, `hdised ask`, safeguards from `context.md` §8, 30-question set in `tests/llm/questions.yaml`, optional Streamlit chat.
- **Acceptance criteria**:
  - [ ] A query containing a write clause is always rejected (test).
  - [ ] Execution accuracy and mean response time in `reports/llm_eval.md`.

### Session 16: Documentation and submission `[Dec 21–31]` · G5
- **Scope**: `dbt docs generate`, final README, sample datasets in `data/`, update of `docs/architecture.html`, ADR review.
- **Acceptance criteria**:
  - [ ] Fresh clone + README instructions = working pipeline.
  - [ ] All goals G1–G5 checked off.
