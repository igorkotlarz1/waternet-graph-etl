# Progress

> Updated by `/end-session`. Newest entry on top.

## Status

| Session | State | Date |
|---|---|---|
| 1 | done | 2026-12-17 |
| 2 | done | 2026-12-17 |
| 3 | done (QGIS check pending) | 2026-12-17 |
| 4 | done | 2026-12-17 |
| 5 | done | 2026-12-18 |
| 6 | done | 2026-12-18 |
| 7 | done | 2026-12-18 |
| 8 | done | 2026-12-18 |
| 9 | done | 2026-12-18 |
| 10 | done (QGIS check pending) | 2026-12-18 |
| 11 | done | 2026-12-18 |
| 12 | done | 2026-12-18 |
| 13 | done | 2026-12-19 |
| 14 | done (real model to check on the PC) | 2026-12-23 |
| 15 | to do | |
| 16 | in progress (README, code tour, diagram) | 2026-12-21 |

## Later

- Old runs in `raw` are never deleted by the ETL; a cleanup command may be useful later.
- The quality gate does not re-check isolation after quarantine: on injected Net3 (seed 42) four junctions and reservoir `River` lose all their edges to the quarantine cascade and reach marts as isolated nodes (Q2 lists them). A gate rule could quarantine them or report them as a WARNING.
- `wntr` 1.5.0 imports `six` without declaring it as a dependency; `six` is listed explicitly in `pyproject.toml`. Drop it once WNTR fixes its metadata.

## Session log

### Session 14: LLM inconsistency report (2026-12-23)
- Done (on top of the Ollama client and the number/ID verifier merged earlier): `etl/llm/report.py` and `hdised llm-report [--run-id] [--model] [--attempts 3] [--out reports/llm_report.md]`. Facts JSON from the last transform (gate counts, per rule with findings: catalogue text, severity as reported, counts, 10 example IDs, plus totals), a system prompt that forbids computed numbers, then up to `--attempts` drafts: each is checked by the verifier and a rejected one is sent back with its feedback. No verified draft means exit 1 and no file. The report holds the verified text and the facts as an appendix.
- Tests (fake models): a draft with an invented number is rewritten after feedback; a model that keeps inventing values fails without text; on injected Net3 (seed 42) an honest model gives a report and a lying one leaves no file.
- Not verified: a real model. The cloud container has no Ollama; check `uv run hdised llm-report` on the PC with `qwen2.5-coder:7b`.
- Next step: rest of Session 16 (sample datasets, dbt docs, fresh-clone check), then Session 15.

### Session 16, part 1: MVP documentation (2026-12-21)
- Done: `README.md` rewritten for the course instructor: MVP status mapped to the assignment requirements, own extensions, results on Net3, tech stack, quick start with `run-all`, commands, outputs, rules and queries, accurate repository layout. New `docs/code-tour.md`: a step-by-step tutorial through the code following one `run-all` (files, functions, inputs and outputs, what to look at after each step, tests, recipes). New `docs/pipeline-overview.svg` (high-level flow in the style of the architecture document, shown in the README) and `docs/pipeline-architecture.svg`: detailed as-built pipeline diagram with the tech stack per layer and the state of the LLM extension.
- Goals G1, G3, G4, G6, G7, G8 checked off (their sessions are merged).
- Not done (rest of Session 16): sample input/output datasets committed to `data/` (G5, the folders are git-ignored), `dbt docs generate` (G2), refresh of `docs/architecture.html` (written before implementation: WNTR 1.3, schedule, L-Town), fresh-clone check, ADR review.

### Session 13: Evaluation and run-all (2026-12-19)
- Done: `etl/evaluate.py` and `hdised evaluate [--run-id N] [--ground-truth PATH] [--out reports/evaluation.md]`: scores `validation.issues` against `ground_truth.csv` per rule, one object per rule, each finding classified as TP (object or an ID in the details of a row expected for the rule), collateral (object, end nodes or edges touched by another injected error) or FP; a row is detected when its rule reports its object (V15: every cut-off node). Writes a table with injected, detected, findings, TP, collateral, FP, strict precision, precision, recall and F1, plus missed errors and false positives. On a clean run it is the false-positive test (exit 1 on any ERROR finding). `etl/pipeline.py` and `hdised run-all [--inject --seed --rate --add-valves] [--data-dir] [--reports-dir]`: extract, inject, load-raw, transform, report, load-graph, queries, evaluate in one process with a line and timing per step; the first failing step stops it with exit 1.
- Decisions (brief accepted as recommended): collateral findings count as correct in precision (they are real injected defects) and strict precision is shown next to it; one run per `run-all` call, the latest run owns `reports/queries.md` and `reports/evaluation.md`; the e2e test runs with the default `pytest` and skips without the services (`pytest -m "not e2e"` to leave it out). Tests cover the scoring core and one e2e run, per Igor's guidance to test what can realistically break.
- Results: `run-all` clean Net3 about 37 s with a cold WNTR import (0 violations, false-positive test passed); `run-all --inject` seed 42 about 18 s: 60 injected errors, recall 1.00 for all ten rules with ground truth, 99 findings = 70 TP + 29 collateral + 0 FP (precision 1.00, strict 0.71; collateral on V07 from self-loops, V12/V15 on duplicate and cut-off nodes, V13 next to broken references, V14 crossed partners).
- Verified: `ruff check`, `ruff format --check`, `pytest` (136 passed) with PostGIS and Neo4j 5.26 + APOC + GDS in Docker, including the e2e test (both `run-all` variants through the CLI on a throwaway database).
- Next step: Session 16 (MVP deliverables) or the LLM sessions 14–15 if time allows.

### Session 12: Queries Q1–Q8 (2026-12-18)
- Done: `cypher/q1.cypher` … `q8.cypher` (header with title, "Proves:" and `@param` defaults computed by Cypher) and `hdised queries [--out reports/queries.md] [--param name=value]` (`etl/queries.py`): runs the queries in order in one READ session, prints tables, writes Markdown (description, Cypher, parameters, up to 20 rows), drops the GDS projection, then compares Q6 with `staging.int_components` (V15) on the number of components without a source, because V15 groups every supplied node under one component id `source`. Exit code 1 on a failed query or a Q6/V15 mismatch.
- Decisions (brief accepted as recommended): Q6 must equal V15 only when nothing is quarantined; otherwise both counts are shown. Q7 uses `apoc.path.subgraphNodes` over `PIPE`, and its default pipe is the one next to a valve whose segment has the most boundary valves (the first pipe when there are no valves). Output in `reports/queries.md` as in the plan.
- Results: clean Net3: Q1 = marts (97 nodes, 119 relationships, 47 214.6 m), Q2 empty, Q5 Lake → 109 in 3 136.4 m, Q6 1 component, 0 without a source = V15, Q7 on pipe 101 has no valve to close (no valves in clean Net3). Injected Net3 (seed 42, valves 0.2): Q6 12 components (14 in staging before quarantine), Q7 isolates pipe 186 by closing V205, V207, V217, V235, V315 (21 nodes, 32.0 l/s cut off), Q2 finds five nodes left isolated by the quarantine cascade (see Later).
- Verified: `ruff check`, `ruff format --check`, `pytest` (133 passed) with PostGIS and Neo4j 5.26 Community + APOC 5.26.35 + GDS 2.13.4 in Docker: all eight queries on clean Net3 without errors, Q1 equal to marts, Q4 node and relationship counts, Q6 = V15, graph unchanged after the queries, a write query refused by the READ session, Q7 non-empty valves on `--add-valves` data, parameter override, CLI output and Markdown sections. A self code-review (Graphify's free plan is used up) found six issues, all fixed with tests: Q6 compared with V15's merged `source` group, the GDS projection drop outside error handling, Q3 showing a non-shortest path, a missing staging crashing the V15 check, Q7's default ignoring pipes on a valve's start side, and Q5 picking a junction without demand.
- Next step: Session 13, evaluation and run-all.

### Session 11: Neo4j load (2026-12-18)
- Done: `etl/load_graph.py` and `hdised load-graph [--run-id N] [--batch-size 1000]`. Reads `marts.graph_nodes` / `marts.graph_edges` only; creates uniqueness constraints on `Node.id` and on the `id` of `PIPE`, `PUMP`, `VALVE`; then, in one transaction, deletes every relationship that is not in marts as (type, id, ends) of this run, writes nodes with `UNWIND` + `MERGE (n:Node {id})` in batches, sets the type label and removes the others, writes relationships with `MERGE (a)-[:TYPE {id}]->(b)`, and `DETACH DELETE`s every node that is not a `:Node` of this run in marts (the database mirrors marts). Properties: marts columns plus `run_id`, `network` and a cartesian `location` point (srid 7203, EPSG:2180 metres). Reconciliation: counts per label and type, `length_m` sum per type (1 mm), totals over the whole database, number of connected components (the same union-find on marts and on the graph read back from Neo4j); a mismatch rolls the transaction back (the previous graph stays), raises `ReconciliationError` and the CLI exits 1. Marts holding more than one run is refused. Plain Cypher, no APOC or GDS.
- Decisions (brief accepted as recommended): relationship uniqueness constraints (supported by Neo4j 5.26 Community); stale objects are deleted by `run_id` rather than by wiping the graph; graph tests reset the Neo4j database because the graph is derived data.
- Results: injected Net3 (seed 42): 115 nodes (110 Junction, 3 Tank, 2 Reservoir), 107 relationships (85 PIPE, 1 PUMP, 21 VALVE), 12 components in marts and Neo4j. Clean Net3 after it: 27 stale nodes and 107 stale relationships removed, 97 nodes, 119 relationships, 1 component.
- Verified: `ruff check`, `ruff format --check`, `pytest` (124 passed) with PostGIS and Neo4j 5.26 Community in Docker: two loads (batch 7 and 1000) give an identical graph, switching runs leaves no object of the old run, a reload repairs a tampered graph (wrong label, foreign node, moved relationship, lost property), reconciliation names the failing checks, a failed load leaves the previous graph untouched, foreign nodes and relationship types are removed, the CLI exits 1 on a mismatch, a wrong `--run-id`, marts with two runs, a missing marts schema or an unreachable Neo4j. A self code-review (Graphify's free plan is used up) found six issues, all fixed with tests: non-atomic load, mixed-run marts passing the check, rounded length comparison, foreign objects invisible to reconciliation, null ids escaping deletion, and constraint errors shown as tracebacks.
- Not verified here: the load against the repository's `docker compose` Neo4j with APOC and GDS (the cloud test container has neither; the loader does not use them).
- Next step: Session 12, queries Q1–Q8.

### Session 10: Quality gate, marts and report (2026-12-18)
- Done: dbt models tagged `gate`: `validation.issues` (unions the `store_failures` table of every test with `meta.rule_id`, found by walking dbt's graph at compile time; row tests V01–V05 normalised to object ID, CSV line and column/value), `validation.quarantine` (ERROR objects plus edges whose end node is quarantined or missing, reason `endpoint_quarantined`), `marts.graph_nodes` / `marts.graph_edges` (staging minus quarantine, `has_warning`, `warning_rules`, Neo4j label, x/y, GiST index) and gate tests (unique/non-null IDs and geometry, dictionary values, mart edges point at mart nodes, one quarantine row per object). `hdised transform` now runs `seed`, `run --exclude tag:gate`, `test --exclude tag:gate`, `run --select tag:gate`, `test --select tag:gate`; a failing gate test is a `TransformError`, and the CLI prints a gate summary. `hdised report [--run-id N] [--out-dir reports]` (`etl/report.py`, Jinja2 template `etl/templates/report.html.j2`) writes `report.html`, `issues.csv` and `issues.gpkg` to `reports/<network>/run_<id>/`; it refuses a run other than the one the warehouse holds.
- Decisions (brief accepted as recommended): edges of quarantined nodes are quarantined too (cascade); `jinja2>=3.1` added to `pyproject.toml` (already installed with dbt-core); all copies of a duplicated ID are quarantined, objects without an ID never reach marts.
- Results: clean Net3 passes unchanged (97 nodes, 119 edges in marts, 0 issues). Injected Net3 (seed 42, valves 0.2): 105 findings; 17 nodes and 35 edges quarantined (5 by the cascade), 115 nodes and 107 edges in marts, 28 edges with warnings. No node with a WARNING reaches marts here because every warned node (V09, V12) is also stranded (V15).
- Verified: `ruff check`, `ruff format --check`, `pytest` (112 passed) including PostGIS tests: no ERROR object in marts, staging = marts + quarantine per ID, mart edges only between mart nodes, issue counts equal the rule counts, warnings flagged with their rules, report HTML/CSV/GeoPackage read back (four layers, EPSG:2180, counts). Shared PostGIS fixtures moved to `tests/conftest.py`.
- Not verified here: opening `issues.gpkg` in QGIS on an OSM basemap (needs a desktop).
- Known limitation: a wrong-type geometry (V06, e.g. a node drawn as a line) is listed in `issues.csv` but left out of the GeoPackage layer, which holds one geometry type.
- Next step: Session 11, Neo4j load with reconciliation.

### Session 9: Topology and domain rules V11–V16 (2026-12-18)
- Done: model `int_components` (schema `staging`: degree, component ID from a recursive reachability CTE over undirected edges regardless of status, component size, whether it has a tank or reservoir), GiST indexes on `stg_nodes`/`stg_edges` (post-hook), seed `validation_exceptions.csv` (`network, rule_id, object_id, related_id, reason`), and singular tests `v11_self_loop`, `v12_isolated_node`, `v13_dangling_pipe`, `v14_crossing_without_node`, `v15_component_without_source`, `v16_elevation_outlier` with descriptions in `dbt/tests/schema.yml`. `hdised transform` now runs `dbt seed`, `dbt run`, `dbt test` instead of `dbt build`, because `build` skips models downstream of a failing test (V01 on staging would skip `int_components` and V12/V13/V15).
- Decisions (brief accepted as recommended): the crossing of Net3 pipes 281 and 283 (drawn in the original model) is a reviewed exception; V16 only for junctions with a threshold of max(3 scaled MADs, 25 m); V15 reports every stranded node, connectivity is topological. Refinements found on the data: V16 needs at least 2 distinct junction neighbours (pump discharge node 10 and tank inlet node 40 have one neighbour each and differ from it by 32–38 m) and reports only local maxima (a spike also shifts its neighbours' medians).
- Verified: `ruff check`, `ruff format --check`, `pytest` (102 passed). Clean Net3: 0 violations for V01–V16, `hdised transform` about 7 s (asserted < 60 s). Injected Net3 (seed 42): V11 exactly the 6 self-loops; V13 the 6 dangling pipes, V14 the 6 added crossing pipes, V15 all cut-off nodes of the 6 removed bridges; V12 and V15 equal an independent check of the CSV topology. Hand-made run: isolated nodes (V12, V15) and an elevation typo (V16, only the spiked junction).
- Known overlaps for evaluation (Session 13): duplicate nodes are isolated (V12, V15); a removed bridge that strands a single node gives V12; a self-loop on a pendant pipe strands its other node (V15); a broken reference or a dangling pipe can leave a neighbouring pipe end at a degree-1 node next to the moved geometry (extra V13 on the partner edge); V14 reports both pipes of a crossing.
- Self-review fixes (each covered by a test): `int_components` walks out from all sources at once (linear) and labels only the stranded part by full reachability, instead of materialising every reachable pair; the degree counts distinct edge ends (a duplicated row does not hide a dead end from V13); a component whose nodes have no `node_type` still counts as sourceless (V15); the GiST index uses the dbt-postgres `indexes` config, because a fixed-name post-hook collided with the `__dbt_backup` table and the index was missing after every second run.
- Known limitation: V16 reports only local maxima, so of two adjacent elevation typos only the larger one is reported (the other shows up once the first is fixed).
- Next step: Session 10, quality gate, marts and report.

### Session 8: Geometry rules V06–V10 (2026-12-18)
- Done: singular dbt tests in `dbt/tests/` with descriptions in `dbt/tests/schema.yml`: `v06_invalid_geometry` (unparsable, invalid, empty, wrong type, wrong SRID; reasons in `details.problems`), `v07_endpoint_snap` (WARNING, gap 1 mm–0.5 m) and `v07_endpoint_gap` (ERROR, > 0.5 m), `v08_length_mismatch` (pipes and valves, ±10 %), `v09_duplicate_node` (DBSCAN eps 0.1 m), `v10_duplicate_pipe` (same unordered node pair, Hausdorff < 1 m, different IDs). Every test returns `object_type`, `object_id`, `details` (jsonb with the measured values) and `geom`; tolerances are dbt vars. Staging parses geometry with `staging.try_geom` (created in `on-run-start`), so unparsable text gives NULL and a V06 finding instead of aborting the build; `geom` in staging is NULL unless it is in EPSG:2180 (a geometry in another CRS is reported by V06 and never reaches the spatial rules or marts); V02 now checks `geom_wkt`.
- Decisions (brief accepted as recommended): V07 split into two tests (one dbt severity per test); V09 and V10 report only the redundant object (V09 keeps the node with most edges, V10 the smaller ID), so findings match the ground truth one to one; documented overlaps are allowed.
- Verified: `ruff check`, `ruff format --check`, `pytest` (102 passed). Clean Net3: 0 violations for V01–V10. Injected Net3 (seed 42): V07, V08, V09 find exactly the injected errors (6 each); V07 also reports the 6 self-loops (known overlap, see below). V06 and V10 are checked on a hand-made run (bad WKT, a node and a pipe in EPSG:4326, LINESTRING node, empty point; a pipe re-entered in the opposite direction is flagged, a second pipe on another route is not).
- Known overlap for evaluation (Session 13): a self-loop (V11) keeps its drawn geometry, so V07 fires on it too.
- Next step: Session 9, topology and domain rules V11–V16.

### Session 7: dbt staging and rules V01–V05 (2026-12-18)
- Done: dbt project in `dbt/` (profile from `PG_*` environment variables, custom schema names used verbatim: `staging`, `validation`), source `raw`, models `stg_nodes` and `stg_edges` (one run: `--vars '{run_id: N}'`, default the latest in `raw.runs`; numeric casts that turn non-numbers into NULL, `ST_GeomFromText` with SRID 2180, `geom_is_valid` flag and `ST_MakeValid`), seed `validation_rules.csv` (V01–V16), macros `in_range`, `unique_rows`, `accepted_values_rows`, `relationships_rows` (they return the whole offending rows, so every finding carries the object ID), 24 tests for V01–V05 named `vNN_<what>` with `rule_id` and severity in `meta` and `store_failures` into `validation`. `hdised transform [--run-id N]` runs `dbt build` and prints the violations per rule; it exits 1 only when dbt itself fails.
- Decisions (brief accepted as recommended): `dbt-core` 1.11 and `dbt-postgres` added to `pyproject.toml`; V04 ranges widened to DN 20–3000 mm and roughness 50–200 (Net3 tank connections `20`, `40`, `50` have DN 2514.6 and roughness 199), stored as dbt vars; dbt telemetry off.
- Verified: `ruff check`, `ruff format --check`, `pytest` (100 passed) including integration tests on PostGIS 16-3.4: clean Net3 gives 0 violations; injected Net3 (seed 42, rate 0.05) gives exactly the ground-truth edges per rule (V01 6 duplicated IDs, 12 rows; V02 3; V03 1; V04 2; V05 6).
- Next step: Session 8, geometry rules V06–V10.

### Session 6: Raw load (2026-12-18)
- Done: `etl/load_raw.py` and `etl/sql/raw.sql`: `raw.runs` (bigint identity `run_id`, network, seed, source directory, row counts, SHA-256 of both files, `params` jsonb) and `raw.nodes` / `raw.edges` (all CSV columns as text plus `run_id` and `line_no`). `hdised load-raw --network Net3 [--seed N] [--source DIR]` creates the tables if needed, checks the CSV headers, and loads both files in one transaction via psycopg `COPY` (temporary table numbering the rows, then insert with the `run_id`). Without `--seed` it reads `data/raw/<network>/`, with it `data/injected/<network>/<seed>/` (metadata from `params.json`).
- Decisions (brief accepted as recommended): text columns in `raw` (types and geometry come in dbt staging, invalid rows must reach the rules); `run_id` as an increasing bigint; source resolved from `--network`/`--seed` with `--source` override. `docs/context.md` §4 documents the raw schema.
- Verified: `ruff check`, `ruff format --check`, `pytest` (93 passed) including integration tests on PostGIS 16-3.4 in Docker (a throwaway database per test module; they are skipped when PostGIS is not reachable): exporting a run with `COPY TO` gives the source CSV byte for byte (same SHA-256), a second run leaves the first untouched, duplicate records and empty `to_node` arrive unchanged (NULL), a failing COPY leaves no run behind, CLI success and error paths.
- Next step: Session 7, dbt staging and rules V01–V05.

### Session 5: Error injector, part 2 (2026-12-18)
- Done: five more types in `etl/inject.py`: `dangling_pipe` (V13, one end moved to a new node 0.2–0.9 m short of the original one, non-bridge pipes only), `disconnected_fragment` (V15, removal of a bridge whose cut-off side has no reservoir or tank), `crossing_without_node` (V14, new straight pipe between two junctions of the same component that crosses an existing pipe), `invalid_attributes` (V02/V03/V04 chosen per pipe: empty `to_node`, unknown `edge_type`, negative diameter; the rule is recorded per row), `broken_reference` (V05, `to_node` set to a missing node). Graph types re-evaluate candidates after every change; pool sizes come from the clean network. `--add-valves SHARE` inserts 3 m `TCV` isolation valves at the start of that share of pipes before the errors (no ground truth, IDs in `params.json`); `--types none` gives a clean copy.
- Decisions (brief accepted as recommended): dangling pipe via a new end node (no V07 overlap); only bridges that cut off a sourceless fragment; bridges and components computed with a small BFS (no new dependency); valve length 3 m so V13 does not fire on the shortened pipe.
- Net3 at rate 0.05 with `--add-valves 0.2`: 60 errors (6 per type, invalid attributes split 3/2/1 between V02/V04/V03) and 23 valves.
- Verified: `ruff check`, `ruff format --check`, `pytest` (83 passed): each new type breaks its rule (shapely and graph checks), a removed bridge adds exactly one component without a source, dangling pipes never split the network, crossings never reconnect a cut-off fragment, valves keep the network connected and geometrically consistent.
- Fixed on the way: when no extra rows were added, output columns became `object` and floats were written without the `%.6f` format.
- Known overlaps for evaluation (Session 13): a duplicate node is an isolated, sourceless component, so V12 and V15 fire on it; Net3 has only 23 independent loops, so the dangling-pipe rate is capped at about 0.2.
- Next step: Session 6, raw load into PostGIS.

### Session 4: Error injector, part 1 (2026-12-17)
- Done: `etl/inject.py` with an error-type registry (decorator, registry order = execution order), one seeded `numpy.random.Generator`, five types: `duplicate_node` (V09, copy shifted 0.01–0.09 m), `duplicate_record` (V01, repeated pipe row), `geometry_gap` (V07, endpoint shifted 0.6–5 m on pipes ≥ 100 m), `length_mismatch` (V08, `length_m` × 0.5 or × 3), `self_loop` (V11, `to_node = from_node`). `hdised inject --network --seed --rate --types --raw-dir --out-dir` writes `nodes.csv`, `edges.csv`, `ground_truth.csv` (with a JSON `details` column) and `params.json` to `data/injected/<network>/<seed>/`; `--add-valves` stays a stub until Session 5.
- Decisions (approved brief): `--rate` per error type with a minimum of 1; at most one error per object; the injector reads `data/raw/<network>/` and asks to run `hdised extract` when it is missing. `docs/context.md` §6 updated.
- Net3 at rate 0.05: 29 errors (5 duplicate nodes, 6 of each pipe error type).
- Verified: `ruff check`, `ruff format --check`, `pytest` (69 passed): byte-identical output for the same seed, different seeds differ, every changed object has exactly one ground-truth row and vice versa, each type breaks its rule (checked with shapely), clean input untouched.
- Known overlaps for evaluation (Session 13): a duplicate node is also isolated (V12); a self-loop keeps its geometry, so V07 may fire on it as well.
- Next step: Session 5, error injector part 2.

### Session 3: Georeferencing (2026-12-17)
- Done: `etl/georef.py` (affine transform with uniform scale, rotation around the network centre and offset to an EPSG:2180 origin; scale fitted as the median ratio of EPANET pipe length to drawn length; coordinates rounded to mm; pipe endpoints copied verbatim from the georeferenced nodes; length discrepancy report; GeoPackage writer), `hdised extract` georeferences by default (`--no-georef` keeps local coordinates) and writes `data/output/<network>/georef.json` and `network.gpkg` (layers `nodes`, `edges`, EPSG:2180). Settings `GEOREF_ORIGIN_X/Y` (default Poznań centre 358900, 506500), `GEOREF_ROTATION_DEG`, `GEOREF_SCALE`.
- Net3: scale 224.564 m/unit, extent about 8.3 x 7.0 km around Poznań centre; 66 of 117 pipes differ from their EPANET length by more than 10 % (schematic drawing, pipe 330 is 0.3 m long in EPANET).
- Decisions: ADR-009 (`length_m` = geometric length, original in the new column `length_m_epanet`; `docs/context.md` §4 updated). Parameters and GeoPackage live per network in `data/output/<network>/` instead of a single `data/output/georef.json`.
- Verified: `ruff check`, `ruff format --check`, `pytest` (47 passed): endpoints coincide with nodes (distance 0), geometric length equals `length_m`, GeoPackage layers in EPSG:2180, determinism, JSON round trip.
- Not verified here: opening the GeoPackage in QGIS on an OSM basemap (needs a desktop; to be checked by Igor).
- Dependencies: `geopandas>=1.0` (brings shapely, pyogrio, pyproj), approved.
- Next step: Session 4, error injector part 1.

### Session 2: Extraction from WNTR (2026-12-17)
- Done: `etl/extract.py` (load by WNTR library name or `.inp` path, EPANET type mapping, SI to model units, CSV writer), `hdised extract --network <name|path.inp> --out-dir data/raw` with a per-type summary, 12 new pytest tests (type and status mapping, units, geometry, column completeness, counts vs `describe()`, `.inp` round trip, determinism, CLI).
- Output on Net3: 97 nodes (92 junctions, 3 tanks, 2 reservoirs), 119 edges (117 pipes, 2 pumps, 0 valves). Valves are covered by a synthetic test network.
- Mapping: diameter in mm, length in m, base demand in l/s, reservoir `elevation_m` = fixed head; pumps have no length, diameter or roughness; valves keep diameter and `valve_type`; status OPEN/CLOSED/CV (EPANET ACTIVE maps to OPEN, a pipe with a check valve is CV).
- Geometry: `geom_wkt` in local EPANET coordinates without SRID (POINT, LINESTRING from start node through vertices to end node); Session 3 transforms it to EPSG:2180.
- Dependencies: `wntr>=1.5,<2`, `pandas>=2.2` (approved), `six` (undeclared runtime import of wntr).
- Verified: `ruff check`, `ruff format --check`, `pytest` (34 passed). No Docker needed for this session.
- Next step: Session 3, georeferencing.

### Session 1: Project skeleton (2026-12-17)
- Done: `pyproject.toml` (uv, Python 3.11, Typer, pydantic-settings, psycopg 3.2, neo4j driver 5.x; dev: ruff, pytest), `uv.lock`, `etl/config.py` (settings from `.env`), `etl/doctor.py` (PostgreSQL, PostGIS, warehouse schemas, Neo4j, APOC, GDS), `etl/cli.py` with `doctor` and stub commands `extract`, `inject`, `load-raw`, `transform`, `report`, `load-graph`, `queries`, `evaluate`, `run-all`, `ask` (exit code 2 until implemented), `Makefile`, 23 pytest tests (config, CLI, doctor).
- Verified: `docker compose up -d --wait` (both healthy), `hdised doctor` all green against live PostGIS 16.4 / PostGIS 3.4.3 / Neo4j 5.26 / APOC / GDS 2.13.4, `ruff check`, `ruff format --check`, `pytest`.
- Not done / known issues: none. Note: Neo4j downloads the GDS plugin from graphdatascience.ninja on the first start, so the first `docker compose up` needs internet access.
- Decisions: none (branch naming follows the project rule `milestone-N-<slug>`, one PR per session).
- Key files: `pyproject.toml`, `Makefile`, `etl/cli.py`, `etl/config.py`, `etl/doctor.py`, `tests/`.
- Next step: Session 2, extraction from WNTR (adds the `wntr` and `pandas` dependencies, needs approval).

### Session 0: preparation (2026-11-09)
- Done: architecture (`docs/architecture.html`), tested `docker-compose.yml` (PostGIS 16 + 3.4, Neo4j 5.26 with APOC), `CLAUDE.md`, `docs/context.md`, `docs/goals.md`, `docs/decisions.md`, session skills. All documentation switched to English.
- Decisions: ADR-001 to ADR-008.
- Open questions: larger demo network (KY or L-Town), georeferencing location (city), list of typical errors from real-world water GIS data.
- Next step: `/start-session 1`.
