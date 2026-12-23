# HDiSED project context

> Reference document. Read the sections the current session needs, not the whole file.
> Visual version of the architecture: `docs/architecture.html`.

## 1. Course and assignment

- Course: **HDiSED**, Data Warehouses and Data Mining Systems. Project 4, medium difficulty, solo.
- Instructor's topic: "ETL: importing CSV or GIS data into a graph of linear infrastructure".
- Minimum scope: two input datasets (point objects and linear connections), topology checks, detection of basic data errors, loading the result into a graph database.
- Deliverables: ETL pipeline, description of validation rules, sample input and output datasets, queries demonstrating a correct import.
- Optional extension: automatic error reporting (duplicates, disconnected components, geometry gaps).
- Theoretical basis: Gorawski M., Grochla K., *Graph representation of linear infrastructure in Smart City IoT systems*. Point objects are vertices, linear segments are edges.
- Deadline: before 1 January 2027.

## 2. Domain: water network in EPANET

| EPANET term | Meaning | In this project |
|---|---|---|
| Junction | network node, demand point | `:Node:Junction` |
| Tank | storage tank | `:Node:Tank` (supply source) |
| Reservoir | fixed-head source | `:Node:Reservoir` (supply source) |
| Pipe | pipe | `[:PIPE]` |
| Pump | pump (a link in EPANET) | `[:PUMP]` |
| Valve | valve (a link in EPANET) | `[:VALVE]` |
| Status | OPEN / CLOSED / CV (check valve) | relationship property |

- Data source: the **WNTR** library (`wntr.network.WaterNetworkModel`), academic networks: **Net3** (about 100 nodes, for development) and a larger network for the demo (KY or L-Town, to be decided).
- Coordinates in `.inp` files use an arbitrary local system. The `georef` step moves them with an affine transform to **EPSG:2180** (Poland CS92). Transform parameters are stored in `data/output/<network>/georef.json`, next to `network.gpkg` (layers `nodes`, `edges`). The scale is fitted as the median ratio of EPANET pipe length to drawn length; the network centre goes to `GEOREF_ORIGIN_X/Y` (default: Poznań centre). After georeferencing, `length_m` is the geometric length (ADR-009).
- No `[VERTICES]` section in `.inp` means a straight line between nodes.

## 3. Architecture

```
.inp ─► extract ─► georef ─► inject ─► CSV ─► raw ─► staging ─► validation ─► gate ─► marts ─► Neo4j ─► Cypher / GDS / LLM
        (Python, WNTR)        (errors +              (PostGIS + dbt)                        (loader +
                               ground truth)                                                 reconciliation)
```

| Layer | Responsibility | Location |
|---|---|---|
| Extraction | WNTR → DataFrame, georeferencing, CSV/GeoPackage output | `etl/extract.py`, `etl/georef.py` |
| Error injector | error injection, `ground_truth.csv` | `etl/inject.py` |
| Raw load | `COPY` into the `raw` schema, `run_id` column | `etl/load_raw.py` |
| Transformations | staging, issues, quarantine, marts | `dbt/models/` |
| Validation | rules V01–V16 as dbt tests | `dbt/tests/`, `dbt/macros/` |
| Report | HTML, CSV and GeoPackage of errors | `etl/report.py` |
| Graph | constraints, `UNWIND`+`MERGE`, reconciliation | `etl/load_graph.py` |
| Analytics | queries Q1–Q8 | `cypher/` |
| Evaluation | rule precision/recall vs ground truth | `etl/evaluate.py` |
| LLM | inconsistency report, text→Cypher | `etl/llm/` |
| Orchestration | Typer CLI `hdised` | `etl/cli.py` |

PostGIS schemas: `raw` (data as received) → `staging` (types, SRID, `ST_MakeValid`) → `validation` (`issues`, `quarantine`) → `marts` (`graph_nodes`, `graph_edges`).

## 4. Data model

### nodes.csv
`node_id` text PK · `node_type` JUNCTION|TANK|RESERVOIR · `elevation_m` numeric · `base_demand_lps` numeric · `geom_wkt` POINT (2180)

### edges.csv
`edge_id` text PK · `edge_type` PIPE|PUMP|VALVE · `from_node`, `to_node` text FK · `length_m` (geometric length of pipes, null for pumps and valves) · `length_m_epanet` (original EPANET length, pipes only) · `diameter_mm` · `roughness` · `status` OPEN|CLOSED|CV · `valve_type` (null for pipes) · `geom_wkt` LINESTRING (2180)

### raw schema (PostGIS)
`hdised load-raw` (`etl/load_raw.py`, DDL in `etl/sql/raw.sql`) loads one CSV pair per run, in one transaction:
- `raw.runs`: `run_id` bigint identity PK, `loaded_at`, `network`, `seed` (null = clean), `source_dir`, `nodes_rows`, `edges_rows`, `nodes_sha256`, `edges_sha256`, `params` jsonb (`params.json` of an injected dataset).
- `raw.nodes`, `raw.edges`: `run_id` FK, `line_no` (data row number in the CSV) and the CSV columns above, **all as text**, no keys. The raw layer accepts every row as received (duplicate IDs, unknown types, empty fields arrive as NULL); casting, geometry and validation happen in dbt `staging`. Runs are only appended, never updated.


### Neo4j graph (`hdised load-graph`)
Built by `etl/load_graph.py` from `marts` only (plain Cypher, no APOC or GDS):
- `(:Node:Junction|Tank|Reservoir {id, node_type, elevation_m, base_demand_lps, x, y, location: point({x, y, srid: 7203}), has_warning, warning_rules, run_id, network})`. `location` is a cartesian point in EPSG:2180 metres.
- `[:PIPE|PUMP|VALVE {id, length_m, diameter_mm, roughness, status, valve_type, has_warning, warning_rules, geom_wkt, run_id, network}]`. Properties that are NULL in marts are absent.
- Relationship direction = EPANET reference direction (`from_node` → `to_node`). Analyses treat the graph as undirected.
- Constraints: `Node.id` unique, and `id` unique per relationship type (`PIPE`, `PUMP`, `VALVE`).
- The Neo4j database holds only the network graph: after a load it mirrors marts, and any other node or relationship is removed.
- Load steps: constraints; then one transaction that deletes every relationship not in marts as (type, id, from, to) of this run, writes nodes with `UNWIND` + `MERGE (n:Node {id})` in batches of 1000 (`--batch-size`), setting the type label and removing the other type labels, writes relationships with `UNWIND` + `MERGE (a)-[:TYPE {id}]->(b)`, and `DETACH DELETE`s every node that is not a `:Node` of this run in marts. Running it twice yields the same graph.
- Reconciliation inside the same transaction: node counts per label and in the whole database, relationship counts and the `length_m` sum per type (tolerance 1 mm) and in total, and the number of connected components (the same union-find on marts and on the graph read back from Neo4j). A mismatch rolls the transaction back (Neo4j keeps the previous graph), prints the table and exits with code 1. `--run-id N` refuses to load if marts holds another run, and marts holding more than one run is refused.

### validation.issues, validation.quarantine, marts (quality gate)
Built by `hdised transform` after the rule tests (dbt models tagged `gate`, `dbt/models/validation/`, `dbt/models/marts/`):
- `validation.issues`: `run_id, rule_id, severity, check_name, object_type (node|edge), object_id, line_no, details jsonb, geom` (EPSG:2180 or NULL). One row per finding; the model unions the `store_failures` table of every test with `meta.rule_id` (row tests V01–V05: `object_id` = node/edge ID, `line_no` = CSV row, `details` = column and value; singular tests V06–V16 as returned). A missing ID (V02) gives `object_id` NULL.
- `validation.quarantine`: `run_id, object_type, object_id, reason, rule_ids text[], related_nodes text[]`; `reason` is `error` (ERROR findings; all copies of a duplicated ID) or `endpoint_quarantined` (an edge whose end node is quarantined or missing).
- `marts.graph_nodes`: `run_id, node_id, node_type, label (Junction|Tank|Reservoir), elevation_m, base_demand_lps, x, y, has_warning, warning_rules text[], geom`.
- `marts.graph_edges`: `run_id, edge_id, edge_type, from_node, to_node, length_m, diameter_mm, roughness, status, valve_type, has_warning, warning_rules text[], geom_wkt, geom`.
- Gate tests (tag `gate`, not rules): unique and non-null IDs and geometry in marts, labels and edge types from the dictionary, both end nodes of every mart edge in `graph_nodes`, one quarantine row per object. A failure is a pipeline bug and stops `transform`.
- `hdised report` writes `reports/<network>/run_<id>/report.html` (gate summary, per-rule summary, findings, quarantine), `issues.csv` and `issues.gpkg` (layers `node_issues`, `edge_issues`, `quarantine_nodes`, `quarantine_edges`, EPSG:2180).

## 5. Validation rule catalog

| ID | Rule | Implementation | Severity |
|---|---|---|---|
| V01 | unique node and edge IDs | `unique_rows` (all copies of a duplicated ID) | ERROR |
| V02 | required fields not null | `not_null` | ERROR |
| V03 | type from the allowed dictionary | `accepted_values_rows` | ERROR |
| V04 | values in range (DN 20–3000 mm, pipe length > 0, roughness 50–200; ranges in `dbt_project.yml` vars) | `in_range` macro | ERROR |
| V05 | edge end nodes exist | `relationships_rows` | ERROR |
| V06 | geometry parses, valid, non-empty, correct type, SRID 2180 | `staging.try_geom` (NULL on unparsable text), `ST_IsValid`, `ST_IsEmpty`, `GeometryType`, `ST_SRID` | ERROR |
| V07 | edge endpoints coincide with their nodes | `ST_Distance(ST_StartPoint/EndPoint)`; two tests: `v07_endpoint_snap` 1 mm–0.5 m (WARNING), `v07_endpoint_gap` > 0.5 m (ERROR) | WARNING/ERROR |
| V08 | attribute length vs geometric length within ±10% (pipes and valves) | `ST_Length` | WARNING |
| V09 | no duplicate nodes at the same location | `ST_ClusterDBSCAN(eps 0.1, minpoints 2)`; per cluster the node with most edges (then smallest ID) is kept, the others reported | WARNING |
| V10 | no duplicate pipes between the same node pair | unordered pair + `ST_HausdorffDistance` < 1 m, different IDs; smaller ID kept | WARNING |
| V11 | no self-loops | `from_node = to_node` | ERROR |
| V12 | no isolated nodes | degree 0 in `int_components` | WARNING |
| V13 | no dangling pipes | end at a degree-1 node within 1 m (`ST_DWithin`) of another edge without a shared node; real dead ends are not reported | WARNING |
| V14 | pipe crossings without a node | `ST_Crosses` + GiST; both edges reported; reviewed crossings in the `validation_exceptions` seed are skipped | WARNING |
| V15 | every connected component has a supply source | `int_components` (recursive CTE, edges undirected, status ignored); every node of a sourceless component reported | ERROR |
| V16 | no elevation outliers | junctions with ≥ 2 junction neighbours: deviation from the neighbour median > max(3 × 1.4826 × MAD, 25 m) and a local maximum | WARNING |

Quality gate: an object with an `ERROR` → `validation.quarantine`, not loaded into `marts`; an edge whose end node is quarantined follows it (`endpoint_quarantined`). `WARNING` → loaded with `has_warning = true` and `warning_rules`.

## 6. Error injector

Parameters: `--rate` (share of objects **per error type**, at least 1: `max(1, round(rate × pool))`, pool = all nodes or all pipes of the clean network), `--seed`, `--types` (`none` = no errors), `--add-valves` (share of pipes that get a synthetic isolation valve, default 0). Input is the clean extracted network in `data/raw/<network>/`; output goes to `data/injected/<network>/<seed>/` (`nodes.csv`, `edges.csv`, `ground_truth.csv`, `params.json`). Each change → one row in `ground_truth.csv` (`object_type, object_id, error_type, expected_rule, details`). An object receives at most one error. The same seed gives byte-identical output. Graph-based types (dangling pipe, disconnected fragment, crossing) re-check their candidates after every change.

| Error | How | Rule |
|---|---|---|
| duplicate node | copy with a new ID shifted by < 0.1 m | V09 |
| duplicate record | repeated row with the same ID | V01 |
| geometry gap | pipe endpoint shifted by 0.6–5 m (pipes ≥ 100 m, so V08 is not triggered too) | V07 |
| dangling pipe | one end detached: the pipe stops 0.2–0.9 m short of its node, at a new degree-1 node (geometry and `length_m` shortened, so V07/V08 are not triggered); only pipes that are not bridges | V13 |
| disconnected fragment | removal of a bridge pipe whose cut-off side has no reservoir or tank; `details.cut_off_nodes` lists that side | V15 |
| length mismatch | `length_m` × 0.5 or × 3 | V08 |
| crossing without a node | added straight pipe between two junctions of the same component, crossing an existing pipe and keeping ≥ 1 m from every other node | V14 |
| invalid attributes | one per pipe, at random: negative diameter (V04), unknown `edge_type` `CONDUIT` (V03), empty `to_node` (V02); `expected_rule` is set per row | V02–V04 |
| broken reference | `to_node` pointing to a non-existent node (`<id>_missing`), geometry unchanged | V05 |
| self-loop | `to_node` set to `from_node`, geometry unchanged (may also trigger V07) | V11 |

Synthetic isolation valves (`--add-valves`, for Q7) are part of the clean network, not errors: they are added before the errors and have no ground-truth rows (their IDs are listed in `params.json`). A valve is a 3 m `VALVE` edge (`TCV`, OPEN) from a junction to a new junction where the shortened pipe continues; 3 m keeps the pipe end outside V13's 1 m tolerance.

Evaluation (`hdised evaluate [--run-id N] [--ground-truth PATH] [--out reports/evaluation.md]`, `etl/evaluate.py`): `validation.issues` of the run built by the last transform against `ground_truth.csv` from the run's source directory. One object per rule (repeated findings of a rule on one object count once). A finding of rule R is a **TP** when its object is the object of a row expected for R or an ID in that row's details (V15: the cut-off nodes; V14: the crossed pipe); **collateral** when the object is named by another ground-truth row, or one of its end nodes, its edges or the IDs in the finding's own details (`near_edge`, `crossing_edges`) is itself an injected object (e.g. a self-loop also fails V07); IDs that only appear in ground-truth details are not expanded further; otherwise an **FP**. A row is detected when R reports its object (V15: every cut-off node). precision = (TP + collateral) / findings, strict precision = TP / findings, recall = detected / injected, F1 from precision and recall; the table lists missed errors and false positives. The clean network is the false-positive test (0 objects with an ERROR finding; exit code 1 otherwise). Net3 seed 42 (rate 0.05, valves 0.2): recall 1.00 for every rule with injected errors, 0 FP, strict precision 0.71 (V07, V12, V13, V14, V15 also flag neighbours of injected errors).

`hdised run-all --network Net3 [--inject --seed 42 --rate 0.05 --add-valves 0.2] [--data-dir data] [--reports-dir reports]` (`etl/pipeline.py`) runs extract, inject (with `--inject`), load-raw, transform, report, load-graph, queries and evaluate in one process, prints one line and the time per step, and stops at the first failing step with exit code 1. One run per call: `reports/queries.md` and `reports/evaluation.md` describe the last one.

## 7. Demonstration queries (Q1–Q8)

`hdised queries [--out reports/queries.md] [--param name=value]` (`etl/queries.py`) runs `cypher/q1.cypher` … `q8.cypher` in order and prints each result; the Markdown file holds, per query, the title, "what it proves", the Cypher, the parameters and up to 20 rows.

- Query files: header `// QN: title`, `// Proves: ...` and `// @param name = <Cypher returning the default>`; several statements are separated by a `;` at the end of a line, and the last one is reported. A `--param` value replaces the default.
- All queries run in one **READ** session, so they cannot change the graph; the GDS projection is in memory and is dropped at the end. Needs APOC and GDS.

| # | Query | What it proves |
|---|---|---|
| Q1 | node counts per label, relationship counts per type, total `length_m` | the import is complete (equal to marts) |
| Q2 | nodes without any relationship | no isolated node passed validation and the gate |
| Q3 | neighbours within 2 hops of a node (default: highest degree) | relationships connect the right nodes |
| Q4 | GDS projection `network`: all nodes, `PIPE`/`PUMP`/`VALVE` undirected, weight `length_m` (default 0 for pumps and valves) | the graph can be analysed with GDS |
| Q5 | Dijkstra from the nearest tank or reservoir to the junction with the highest demand | water can reach the largest consumer; path length in metres |
| Q6 | WCC: components, components without a tank or reservoir | connectivity agrees with V15 |
| Q7 | burst pipe: segment reachable through `PIPE` only (`apoc.path.subgraphNodes`), valves to close and pumps to stop on its boundary, demand cut off (default pipe: next to a valve, with the most boundary valves) | failure isolation with synthetic valves (G8) |
| Q8 | betweenness, top 10 | critical nodes |

- Q6 vs V15: after the queries the WCC result is compared with `staging.int_components` (the model of V15) for the same run. V15 gives every node reachable from a source the component id `source`, so the comparison is on the components **without** a source and on whether any source exists. When nothing is quarantined they must be equal (a mismatch exits with code 1); otherwise quarantine removes objects and can split components, so both numbers are printed without a verdict. A graph run different from the staging run, or an empty or missing staging, is an error.

## 8. LLM layer

- Ollama + `qwen2.5-coder:7b` (about 5 GB VRAM), running natively on Windows (PC with RTX 2070).
- **Report** (`hdised llm-report [--model] [--attempts 3] [--out reports/llm_report.md]`, `etl/llm/report.py`): facts JSON built deterministically from the last transform (run, staging, quarantine, cascade, marts and per rule with findings: catalogue text, severity as reported, findings, objects, quarantined objects, up to 10 example object IDs, plus totals so the model never has to add up). The model (`etl/llm/client.py`, temperature 0, seed 42) writes Markdown prose; `etl/llm/verify.py` checks every number and ID in it against the facts, and a coverage check rejects a draft that leaves out a rule with findings or its `## Errors` / `## Warnings` section (so "there are no errors" cannot pass). A rule with any ERROR finding is listed as ERROR, with its findings split by severity. A rejected draft goes back with the verifier's feedback; after the last attempt the command exits with 1 and writes nothing, so the report never holds an unverified value. The file has the verified text and the facts JSON as an appendix. Not part of `run-all` (Ollama runs only on the PC).
- **Text→Cypher**: context from the schema (`apoc.meta.schema`) + few-shot examples; `EXPLAIN` before execution, `READ` session, write clauses blocked, automatic `LIMIT`, timeout. Evaluation: 30 questions with reference queries, execution accuracy.

## 9. Environment

- Windows + **WSL2 (Ubuntu)**, repository on the Linux file system (`~/projects/waternet-graph-etl`), not under `/mnt/c`.
- Docker Engine installed inside Ubuntu (no Docker Desktop, see ADR-007). Python via `uv`. Claude Code runs in WSL.
- Laptop: CPU only, 8–16 GB RAM, PostGIS + Neo4j only. PC: RTX 2070 8 GB, 16 GB RAM, full stack including the LLM.
