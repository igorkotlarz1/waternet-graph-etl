# Code tour: the pipeline step by step

This tutorial follows one run of `hdised run-all` from the EPANET file to the Cypher queries and shows, for every step, which file does the work, what goes in and out, and how to look at the result yourself. Read it top to bottom once; afterwards each section works on its own.

The picture to keep in mind is [`pipeline-overview.svg`](pipeline-overview.svg) (detailed version: [`pipeline-architecture.svg`](pipeline-architecture.svg)):

```
.inp ─► extract ─► georef ─► [inject] ─► CSV ─► raw ─► staging ─► rules V01–V16 ─► issues / quarantine ─► marts ─► Neo4j ─► Q1–Q8
        Python (WNTR, GeoPandas)                   PostGIS + dbt                                        Neo4j (APOC, GDS)
```

Contents

0. [Before you start](#0-before-you-start)
1. [The CLI and settings](#1-the-cli-and-settings)
2. [Extract: EPANET to CSV](#2-extract-epanet-to-csv)
3. [Georeference: local drawing to EPSG:2180](#3-georeference-local-drawing-to-epsg2180)
4. [Inject: a corrupted copy with ground truth](#4-inject-a-corrupted-copy-with-ground-truth)
5. [Load raw: CSV into PostGIS untouched](#5-load-raw-csv-into-postgis-untouched)
6. [Transform: dbt staging](#6-transform-dbt-staging)
7. [Validation rules V01–V16](#7-validation-rules-v01v16)
8. [Quality gate: issues, quarantine, marts](#8-quality-gate-issues-quarantine-marts)
9. [Report](#9-report)
10. [Load the graph and reconcile](#10-load-the-graph-and-reconcile)
11. [Demonstration queries Q1–Q8](#11-demonstration-queries-q1q8)
12. [Evaluate the rules](#12-evaluate-the-rules)
13. [run-all: everything in one command](#13-run-all-everything-in-one-command)
14. [The LLM layer](#14-the-llm-layer)
15. [Tests](#15-tests)
16. [Recipes: changing things](#16-recipes-changing-things)

---

## 0. Before you start

```bash
docker compose up -d --wait   # PostGIS on :5432, Neo4j on :7474 / :7687
uv sync
uv run hdised doctor          # all checks green
```

Run the steps one by one in the order below instead of `run-all`; after each one there is a "Look at it" box with something to open or query. Useful consoles:

```bash
docker exec -it hdised-postgis psql -U hdised -d hdised   # SQL
# Neo4j Browser: http://localhost:7474 (neo4j / password from .env)
```

Five rules hold everything together (from [`CLAUDE.md`](../CLAUDE.md)); you will meet each of them on the way:

1. Pipes, pumps and valves are **relationships**; junctions, tanks and reservoirs are nodes.
2. Validation happens **in PostGIS, before Neo4j**; only the `marts` schema is loaded into the graph.
3. The `raw` schema is never modified; every transformation is a dbt model.
4. The graph load is idempotent (`MERGE` on `id`) and ends with a reconciliation against PostGIS.
5. The LLM never detects or changes data.

## 1. The CLI and settings

| File | Role |
|---|---|
| [`etl/cli.py`](../etl/cli.py) | every `hdised` command, built with Typer; each command parses options, calls one module function and prints a summary |
| [`etl/config.py`](../etl/config.py) | `Settings` (pydantic-settings): database credentials, Ollama, georeferencing; read from `.env` |
| [`etl/doctor.py`](../etl/doctor.py) | `hdised doctor`: PostgreSQL + PostGIS version, the four schemas, Neo4j, APOC, GDS |

The CLI is deliberately thin: logic lives in the modules, so `run-all` ([`etl/pipeline.py`](../etl/pipeline.py)) can call the same functions in one process, and tests can call them without the CLI. Errors are module-specific exceptions (`ExtractError`, `LoadError`, `TransformError`, `ReconciliationError`, …) that the CLI turns into a red message and exit code 1.

The warehouse schemas are created once by [`docker/postgres-init/01-init.sh`](../docker/postgres-init/01-init.sh) when the PostGIS container starts for the first time: `raw`, `staging`, `validation`, `marts`.

## 2. Extract: EPANET to CSV

```bash
uv run hdised extract --network Net3
```

| | |
|---|---|
| Code | [`etl/extract.py`](../etl/extract.py): `load_network`, `nodes_frame`, `edges_frame`, `extract` |
| In | a WNTR example network name (`Net3`) or a path to any `.inp` file |
| Out | `data/raw/Net3/nodes.csv`, `edges.csv` |

What happens:

1. `load_network` builds a `wntr.network.WaterNetworkModel` from the file.
2. `nodes_frame` maps every EPANET node to one row: `node_type` is `JUNCTION`, `TANK` or `RESERVOIR`; elevation in metres; base demand converted from m³/s to l/s; geometry as `POINT` WKT.
3. `edges_frame` maps every link: pipes, pumps and valves become rows with `edge_type` `PIPE`/`PUMP`/`VALVE`, `from_node`, `to_node`, diameter in mm, roughness, `status` (`OPEN`, `CLOSED`, `CV` for a check valve) and a `LINESTRING` from the start node through any drawn vertices to the end node.

The columns are the data model of [`context.md` §4](context.md#4-data-model). This is the "two input datasets (point objects and linear connections)" the assignment asks for.

> **Look at it.** `head -3 data/raw/Net3/nodes.csv data/raw/Net3/edges.csv`. Net3 gives 97 nodes (92 junctions, 3 tanks, 2 reservoirs) and 119 edges (117 pipes, 2 pumps).

## 3. Georeference: local drawing to EPSG:2180

EPANET coordinates are an arbitrary drawing. `extract` therefore calls the georeferencing step unless you pass `--no-georef`.

| | |
|---|---|
| Code | [`etl/georef.py`](../etl/georef.py): `fit_scale`, `build_params`, `transform_nodes`, `transform_edges`, `write_geopackage` |
| Out | the CSVs above in EPSG:2180, plus `data/output/Net3/georef.json` and `network.gpkg` |

1. `fit_scale` computes metres per drawing unit as the median ratio of the EPANET pipe length to the drawn length.
2. `build_params` makes an affine transform: uniform scale, optional rotation around the network centre, and an offset that puts the centre at `GEOREF_ORIGIN_X/Y` (default: Poznań).
3. Coordinates are rounded to millimetres, and every pipe end is copied from its node, so endpoints coincide exactly.
4. `length_m` becomes the geometric length; the EPANET value is kept in `length_m_epanet` ([ADR-009](decisions.md): the academic drawings are schematic, so otherwise V08 would fire on clean data).

> **Look at it.** Open `data/output/Net3/network.gpkg` in QGIS over an OpenStreetMap layer: the network lies over Poznań, layers `nodes` and `edges`, CRS EPSG:2180.

## 4. Inject: a corrupted copy with ground truth

```bash
uv run hdised inject --network Net3 --seed 42 --rate 0.05 --add-valves 0.2
```

| | |
|---|---|
| Code | [`etl/inject.py`](../etl/inject.py) |
| In | the clean `data/raw/Net3/` |
| Out | `data/injected/Net3/42/`: `nodes.csv`, `edges.csv`, `ground_truth.csv`, `params.json` |

Real network data is not available with known errors, so the project makes its own: a corrupted copy where every change is written down. That is what lets [step 12](#12-evaluate-the-rules) measure the rules.

How the module is organised:

- `Network` holds the two DataFrames and helpers (`adjacency`, `node_point`, `unique_edge_id`, …).
- Each error type is one function decorated with `@register(name, object_type, expected_rule, pool, candidates)`. The registry order is the execution order, and one `numpy.random.Generator(seed)` drives every choice, so the same seed gives byte-identical files.
- `--rate` is the share of objects per error type (at least 1). An object receives at most one error.
- Graph-based types (`dangling_pipe`, `disconnected_fragment`, `crossing_without_node`) are `sequential`: candidates are recomputed after each change, with a small BFS (`component`, `_bridge_sides`) to find bridges and components.

| Error type | What it does | Should be caught by |
|---|---|---|
| `duplicate_node` | copy of a node a few centimetres away | V09 |
| `duplicate_record` | repeated pipe row with the same ID | V01 |
| `geometry_gap` | pipe end moved 0.6–5 m away from its node | V07 |
| `length_mismatch` | `length_m` × 0.5 or × 3 | V08 |
| `self_loop` | `to_node = from_node` | V11 |
| `dangling_pipe` | pipe stops 0.2–0.9 m short of its node | V13 |
| `disconnected_fragment` | removes a bridge, cutting off a part without a tank or reservoir | V15 |
| `crossing_without_node` | new pipe crossing an existing one without a junction | V14 |
| `invalid_attributes` | negative diameter, unknown type or empty `to_node` | V04 / V03 / V02 |
| `broken_reference` | `to_node` points to a node that does not exist | V05 |

`--add-valves 0.2` first inserts 3 m isolation valves on 20 % of pipes. They are part of the "clean" network (no ground-truth rows) and exist so that Q7 has valves to close.

> **Look at it.** `column -s, -t < data/injected/Net3/42/ground_truth.csv | head`: one row per change with `object_id`, `error_type`, `expected_rule` and JSON `details`. Seed 42 gives 60 errors and 23 valves.

## 5. Load raw: CSV into PostGIS untouched

```bash
uv run hdised load-raw --network Net3 --seed 42     # without --seed: the clean network
```

| | |
|---|---|
| Code | [`etl/load_raw.py`](../etl/load_raw.py), DDL in [`etl/sql/raw.sql`](../etl/sql/raw.sql) |
| Out | a new row in `raw.runs` and the data in `raw.nodes`, `raw.edges` |

1. `resolve_source` picks the directory (`--source`, else injected `<net>/<seed>`, else clean `<net>`) and reads `params.json` if present.
2. `ensure_schema` creates the tables if needed; `load_raw` checks the CSV headers.
3. In one transaction: insert a `raw.runs` row (network, seed, row counts, SHA-256 of both files, params) and get a new `run_id`; then `COPY` each file into a temporary table that numbers the rows, and insert them with the `run_id` and `line_no`.

Every column in `raw` is **text** and there are no keys. That is on purpose: a duplicated ID, a non-numeric diameter or an unparsable geometry must arrive as received, so the rules can report it. Runs are only appended (invariant 3).

> **Look at it.** `select run_id, network, seed, nodes_rows, edges_rows from raw.runs order by run_id;`

## 6. Transform: dbt staging

```bash
uv run hdised transform          # validates the latest run; --run-id N for another one
```

| | |
|---|---|
| Code | [`etl/transform.py`](../etl/transform.py), dbt project in [`dbt/`](../dbt/) |
| Out | `staging.*`, `validation.*`, `marts.*` for one `run_id` |

`transform` runs dbt in-process (`dbtRunner`) with the database settings passed as environment variables to [`dbt/profiles.yml`](../dbt/profiles.yml). It runs five dbt commands in this order (`DBT_STEPS`):

| # | dbt command | Builds |
|---|---|---|
| 1 | `seed` | `validation_rules.csv` (rule catalog), `validation_exceptions.csv` (reviewed exceptions) |
| 2 | `run --exclude tag:gate` | staging models and `int_components` |
| 3 | `test --exclude tag:gate` | the rule tests V01–V16, each stores its failing rows |
| 4 | `run --select tag:gate` | `validation.issues`, `validation.quarantine`, `marts.graph_nodes`, `marts.graph_edges` |
| 5 | `test --select tag:gate` | gate tests: a failure here is a pipeline bug and stops `transform` |

It is not `dbt build` because `build` skips models downstream of a failing test, and failing tests are the normal case on corrupted data. A failing **rule** test is not an error of `transform`; it is a finding.

The staging models:

- [`stg_nodes.sql`](../dbt/models/staging/stg_nodes.sql), [`stg_edges.sql`](../dbt/models/staging/stg_edges.sql) take one run (`{{ selected_run() }}`: the `run_id` var or the latest run), cast numbers with `to_number` (a non-number becomes NULL instead of failing), parse WKT with `staging.try_geom` (NULL instead of an exception, created in `on-run-start`), keep `geom` only in SRID 2180 and repair it with `ST_MakeValid`.
- [`int_components.sql`](../dbt/models/intermediate/int_components.sql) computes, per node, its degree and its connected component with a recursive CTE over undirected edges, plus whether the component has a tank or reservoir. Rules V12, V13 and V15 read it.

Tolerances (V04 ranges, V07 snapping distance, V08 ±10 %, V09 radius, …) are dbt vars in [`dbt_project.yml`](../dbt/dbt_project.yml).

> **Look at it.** `select node_id, degree, component_id, component_has_source from staging.int_components order by degree limit 10;`

## 7. Validation rules V01–V16

Every rule is a dbt test with `meta: {rule_id: Vxx, severity: ERROR|WARNING}` and `store_failures`, so its failing rows land in a table `validation.<test name>`. The catalog is [`dbt/seeds/validation_rules.csv`](../dbt/seeds/validation_rules.csv); descriptions and full reasoning are in [`context.md` §5](context.md#5-validation-rule-catalog).

There are two kinds:

**Row tests, V01–V05** (attributes), declared in [`dbt/models/staging/schema.yml`](../dbt/models/staging/schema.yml) with the generic tests in [`dbt/macros/row_tests.sql`](../dbt/macros/row_tests.sql) and [`in_range.sql`](../dbt/macros/in_range.sql). They return the whole offending staging row, so a finding always knows its object ID and CSV line:

```yaml
- name: node_id
  data_tests:
  - unique_rows:
      name: v01_unique_node_id
      config: {severity: error, meta: {rule_id: V01, severity: ERROR}}
```

**Singular tests, V06–V16** (geometry and topology), one SQL file each in [`dbt/tests/`](../dbt/tests/). Each returns `object_type`, `object_id`, `details` (JSON with the measured values) and `geom`. The simplest one:

```sql
-- dbt/tests/v11_self_loop.sql
{{ config(severity='error', meta={'rule_id': 'V11', 'severity': 'ERROR'}) }}
select distinct 'edge' as object_type, edge_id as object_id,
       jsonb_build_object('node', from_node, 'edge_type', edge_type) as details, geom
from {{ ref('stg_edges') }}
where from_node is not null and from_node = to_node
```

| Group | Rules | PostGIS tools used |
|---|---|---|
| attributes | V01 unique IDs, V02 not null, V03 dictionary, V04 ranges, V05 references | plain SQL |
| geometry | V06 valid geometry, V07 endpoint gap, V08 length mismatch, V09 duplicate nodes, V10 duplicate pipes | `ST_IsValid`, `ST_Distance`, `ST_Length`, `ST_ClusterDBSCAN`, `ST_HausdorffDistance` |
| topology | V11 self-loop, V12 isolated node, V13 dangling pipe, V14 crossing without a node, V15 component without a source, V16 elevation outlier | `int_components`, `ST_DWithin`, `ST_Crosses` with GiST indexes, median/MAD |

Worth reading as examples: [`v07_endpoint_gap.sql`](../dbt/tests/v07_endpoint_gap.sql) (geometry against attributes), [`v14_crossing_without_node.sql`](../dbt/tests/v14_crossing_without_node.sql) (spatial join and the exceptions seed), [`v15_component_without_source.sql`](../dbt/tests/v15_component_without_source.sql) (graph connectivity in SQL).

> **Look at it.** `uv run hdised transform` prints a table of violations per rule. On clean Net3 every count is 0; on seed 42 each rule finds its injected errors.

## 8. Quality gate: issues, quarantine, marts

The models tagged `gate` turn the test results into the decision "what may go to the graph".

| Model | What it is |
|---|---|
| [`validation/issues.sql`](../dbt/models/validation/issues.sql) | one row per finding: `rule_id, severity, object_type, object_id, line_no, details, geom`. At compile time it walks dbt's graph, finds every test with `meta.rule_id` and unions their failure tables, so a new rule is picked up without touching this model |
| [`validation/quarantine.sql`](../dbt/models/validation/quarantine.sql) | one row per object held back: reason `error` (any ERROR finding; all copies of a duplicated ID) or `endpoint_quarantined` (an edge whose end node is held back or missing) |
| [`marts/graph_nodes.sql`](../dbt/models/marts/graph_nodes.sql), [`graph_edges.sql`](../dbt/models/marts/graph_edges.sql) | staging minus quarantine, with the Neo4j label, `x`/`y`, `has_warning` and `warning_rules` |

So: **ERROR stops an object, WARNING travels with it** as a flag. Gate tests in [`marts/schema.yml`](../dbt/models/marts/schema.yml) check that marts has unique non-null IDs and every mart edge points at mart nodes.

> **Look at it.** `select reason, object_type, count(*) from validation.quarantine group by 1, 2;` and `select count(*) from marts.graph_nodes;`. Seed 42: 17 nodes and 35 edges quarantined, 115 nodes and 107 edges in marts.

## 9. Report

```bash
uv run hdised report
```

| | |
|---|---|
| Code | [`etl/report.py`](../etl/report.py), template [`etl/templates/report.html.j2`](../etl/templates/report.html.j2) |
| Out | `reports/Net3/run_<id>/report.html`, `issues.csv`, `issues.gpkg` |

`fetch` reads `validation.issues`, `validation.quarantine` and the rule catalog; `summarize` counts findings per rule; `render_html` fills the Jinja2 template (gate summary, per-rule table, every finding, the quarantine); `write_gpkg` writes four layers (`node_issues`, `edge_issues`, `quarantine_nodes`, `quarantine_edges`) in EPSG:2180 for QGIS. This is the "automatic error reporting" option of the assignment.

> **Look at it.** Open `report.html` in a browser; open `issues.gpkg` in QGIS on top of `network.gpkg` to see where the errors are.

## 10. Load the graph and reconcile

```bash
uv run hdised load-graph
```

| | |
|---|---|
| Code | [`etl/load_graph.py`](../etl/load_graph.py) |
| In | `marts.graph_nodes`, `marts.graph_edges` only (ADR-002) |
| Out | the Neo4j graph `(:Node:Junction|Tank|Reservoir)-[:PIPE|PUMP|VALVE]->(:Node)` |

1. `read_marts` reads both mart tables and refuses mixed runs.
2. `ensure_constraints` creates uniqueness constraints on `Node.id` and on the `id` of each relationship type.
3. One transaction does the rest:
   - `_delete_stale_edges`: removes relationships that are not in marts any more,
   - `_write_nodes`: `UNWIND $rows MERGE (n:Node {id: row.id}) SET n += row.props, n:Junction REMOVE n:Tank:Reservoir`, in batches of 1000; `location` is a cartesian point in EPSG:2180 metres,
   - `_write_edges`: `MATCH` both ends, `MERGE (a)-[r:PIPE {id: row.id}]->(b)`,
   - `_delete_stale_nodes`: removes everything that is not a node of this run in marts, so the database mirrors marts,
   - `_reconcile`: reads the graph back and compares with marts: node count per label, relationship count and Σ `length_m` per type (1 mm tolerance), totals, and the number of connected components (the same union-find, `count_components`, on both sides).
4. Any mismatch rolls the whole transaction back (Neo4j keeps the previous graph) and the CLI exits 1 with the comparison table.

`MERGE` on `id` makes the load idempotent: running it twice gives the same graph, and switching from the injected run to the clean one leaves no trace of the old run.

> **Look at it.** In Neo4j Browser: `MATCH (n:Node) RETURN labels(n), count(*)` and `MATCH p=(:Reservoir)-[*..3]-() RETURN p LIMIT 30`.

## 11. Demonstration queries Q1–Q8

```bash
uv run hdised queries                       # or e.g. --param pipe_id=114
```

| | |
|---|---|
| Code | [`etl/queries.py`](../etl/queries.py), queries in [`cypher/q1.cypher`](../cypher/q1.cypher) … `q8.cypher` |
| Out | tables in the terminal and `reports/queries.md` |

Each `.cypher` file is self-describing; `parse_query` reads its header:

```cypher
// Q5: Shortest supply path (Dijkstra)
// Proves: water can reach the consumer with the highest demand from a source; ...
// @param consumer_id = MATCH (j:Junction) WHERE j.base_demand_lps IS NOT NULL RETURN j.id ORDER BY j.base_demand_lps DESC, j.id LIMIT 1
MATCH (consumer:Node {id: $consumer_id})
MATCH (source:Node) WHERE source:Tank OR source:Reservoir
CALL gds.shortestPath.dijkstra.stream('network', {sourceNode: source, targetNode: consumer, relationshipWeightProperty: 'length_m'})
...
```

The `@param` default is itself a Cypher query, so the demo always picks a sensible object; `--param` overrides it. `run_queries` runs all eight in one **READ** session (they cannot change the graph), drops the in-memory GDS projection at the end, and then checks Q6 against V15: the number of components without a source in Neo4j must equal the one in `staging.int_components` (compared when nothing was quarantined; otherwise both numbers are printed).

| # | Shows | Uses |
|---|---|---|
| Q1 | counts and total length = marts | Cypher |
| Q2 | no isolated nodes | Cypher |
| Q3 | 2-hop neighbourhood of the busiest node | Cypher paths |
| Q4 | GDS projection `network` (undirected, weight `length_m`) | GDS |
| Q5 | shortest path from a source to the largest consumer | GDS Dijkstra |
| Q6 | connected components, those without a source | GDS WCC |
| Q7 | burst pipe: segment, valves to close, demand cut off | APOC `subgraphNodes` |
| Q8 | top 10 betweenness | GDS betweenness |

> **Look at it.** `reports/queries.md`. Clean Net3: Q1 = 97 nodes / 119 relationships, Q5 Lake → junction 109 in 3 136.4 m, Q6 one component. Seed 42 with valves: Q7 isolates pipe 186 by closing five valves.

## 12. Evaluate the rules

```bash
uv run hdised evaluate
```

| | |
|---|---|
| Code | [`etl/evaluate.py`](../etl/evaluate.py) |
| In | `validation.issues` of the last run and `ground_truth.csv` of its source directory |
| Out | `reports/evaluation.md` |

`score` compares findings with the ground truth, one object per rule:

- **TP**: the rule found the object it was expected to find (for V15: the cut-off nodes; for V14: the crossed pipe too),
- **collateral**: a real side effect of another injected error (a self-loop also fails V07, a removed bridge also isolates a node for V12),
- **FP**: anything else,
- an injected error is **detected** when its expected rule reported it.

Then precision = (TP + collateral) / findings, strict precision = TP / findings, recall = detected / injected, and F1. On a clean network `evaluate` is the false-positive test: any ERROR finding fails it.

> **Look at it.** Seed 42: 60 injected errors, recall 1.00 for every rule, 99 findings = 70 TP + 29 collateral + 0 FP.

## 13. run-all: everything in one command

[`etl/pipeline.py`](../etl/pipeline.py) wraps the steps above in `step(name, action)`: each step is timed, prints one line, and any exception becomes a `PipelineError` naming the step, which stops the pipeline with exit code 1. `queries` fails the pipeline if a query fails or Q6 disagrees with V15; `evaluate` fails it on a false positive of the clean network.

```bash
uv run hdised run-all --network Net3                    # clean: about 40 s
uv run hdised run-all --network Net3 --inject --seed 42 # injected (rate 0.05, valves 0.2 by default)
```

## 14. The LLM layer

In progress (Sessions 14–15). What exists:

- [`etl/llm/client.py`](../etl/llm/client.py): `OllamaClient.generate(prompt, system=...)` over plain HTTP to a local Ollama; the `TextModel` protocol lets tests plug in a fake model.
- [`etl/llm/verify.py`](../etl/llm/verify.py): `Facts.from_json` collects every number and ID of the facts JSON; `verify_text` tokenizes the model's text and lists every number or ID that is not in the facts, so a report cannot invent data.

- [`etl/llm/report.py`](../etl/llm/report.py) (`hdised llm-report`): `build_facts` reads the last transform into a facts JSON (gate counts, per-rule counts, example IDs, totals); `generate_report` asks the model, verifies each draft and sends a rejected one back with the verifier's feedback; with no verified draft after `--attempts` it fails and writes nothing. Output: `reports/llm_report.md` with the facts as an appendix.

Planned: `hdised ask`, which turns a question into read-only Cypher with `EXPLAIN`, a READ session and a `LIMIT` (Session 15). The LLM only reads results; it never decides what is an error and never writes (ADR-006).

## 15. Tests

`uv run pytest -q` runs over 150 tests in [`tests/`](../tests/). They focus on the parts that can really break:

| File | Covers |
|---|---|
| `test_extract.py`, `test_georef.py` | type mapping, units, endpoints on nodes, determinism |
| `test_inject.py` | same seed = same bytes, each error type breaks its rule, ground truth complete |
| `test_load_raw.py` | raw = CSV byte for byte, runs do not mix, failed COPY leaves nothing |
| `test_transform.py`, `test_gate.py` | rules on clean and injected Net3, no ERROR object in marts |
| `test_load_graph.py` | idempotency, tampered graph repaired, reconciliation failure rolls back |
| `test_queries.py`, `test_evaluate.py` | every query runs, Q6 = V15, scoring |
| `test_e2e.py` | both `run-all` variants through the CLI (marked `e2e`) |
| `test_llm_*.py` | Ollama client errors, verifier, report with fake models |

Database tests create a throwaway database and skip themselves when PostGIS or Neo4j is not reachable, so `pytest -m "not e2e"` works on a laptop without containers.

## 16. Recipes: changing things

| I want to… | Do this |
|---|---|
| validate another network | `hdised run-all --network path/to/net.inp` (or a WNTR name such as `Net1`) |
| put the network elsewhere | set `GEOREF_ORIGIN_X/Y` (EPSG:2180) in `.env` |
| change a tolerance | edit the var in `dbt/dbt_project.yml` and run `hdised transform` |
| accept a known false alarm | add a row to `dbt/seeds/validation_exceptions.csv` |
| add a rule | `/new-rule V17` in Claude Code, or: a test in `dbt/tests/` returning `object_type, object_id, details, geom` with `meta.rule_id`, a row in `validation_rules.csv`, a description in `dbt/tests/schema.yml`; `issues` picks it up automatically |
| add a query | `cypher/q9.cypher` with the `// Q9:`, `// Proves:` and `// @param` header |
| add an error type | a function with `@register(...)` in `etl/inject.py` returning `(object_id, details)` |
