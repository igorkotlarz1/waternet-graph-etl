# HDiSED – Water network ETL into a graph

Course project for **HDiSED** (Data Warehouses and Data Mining Systems), Project 4.
Pipeline: EPANET networks (WNTR) → PostGIS + dbt (validation) → Neo4j (graph) → Cypher, GDS, local LLM.

## How we work

- Work happens in **numbered sessions**. Start with `/start-session <n>`, finish with `/end-session`.
- Session plan, acceptance criteria and scope live in `docs/goals.md`. Current state lives in `docs/progress.md`.
- Full domain and architecture context is in `docs/context.md`. Read only the sections the current session needs.
- One session = one goal from `goals.md`. Anything outside the session scope goes to "Later" in `docs/progress.md`; do not implement it.
- Before writing code, present a plan (max 5 steps) and wait for approval.

## Architecture invariants (do not change without a new ADR in `docs/decisions.md`)

1. The stack is fixed: Python 3.11, PostgreSQL 16 + PostGIS 3.4, dbt-core 1.11, Neo4j 5.26 (APOC, GDS), Ollama. **No Airflow.**
2. Pipes, pumps and valves are **relationships** (`:PIPE`, `:PUMP`, `:VALVE`); nodes are `:Node:Junction|Tank|Reservoir`.
3. Validation happens **in PostGIS, before Neo4j**. Only the `marts` schema is loaded into the graph.
4. Every validation rule has an ID `Vxx`, a severity `ERROR`/`WARNING` and is a dbt test. Catalog: `dbt/seeds/validation_rules.csv`.
5. Raw data in the `raw` schema is never modified. All transformations go through dbt.
6. Loading into Neo4j is idempotent (`MERGE` on `id`) and ends with a reconciliation against PostGIS.
7. The LLM **never detects or modifies** data. It describes validation results and generates read-only Cypher.
8. Target CRS is EPSG:2180; tolerances are in metres.
9. Any new dependency in `pyproject.toml` requires the user's approval.

## Conventions

- **Everything in English**: code, identifiers, comments, docstrings, CLI messages, documentation, commit messages.
- The course name in documents is always "HDiSED".
- Commits: Conventional Commits with the session number, e.g. `feat(s04): inject duplicate nodes`.
- One branch per session: `session/NN-short-description`, merged into `main` after `/end-session`.

## Commands

```bash
docker compose up -d                 # PostGIS + Neo4j
uv sync                              # Python dependencies
uv run hdised doctor                 # connectivity check
uv run hdised run-all --network Net3 # full pipeline
uv run pytest -q                     # tests
uv run ruff check . && uv run ruff format --check .
uv run hdised transform              # dbt: staging, rules V01-V16, quality gate, marts
uv run hdised report                 # reports/<network>/run_<id>/: HTML, CSV, GeoPackage
uv run hdised load-graph             # marts -> Neo4j (idempotent MERGE) + reconciliation
uv run hdised queries                # Q1-Q8 from cypher/ -> terminal + reports/queries.md (needs APOC, GDS)
uv run hdised llm-report             # LLM report of the validation results, numbers verified (needs Ollama)
uv run hdised evaluate               # precision/recall/F1 per rule vs ground truth -> reports/evaluation.md
uv run hdised run-all --inject       # whole pipeline on injected Net3 (without --inject: clean)
uv run pytest -q -m "not e2e"        # tests without the end-to-end run
```

## Repository map

`etl/` Python package + `hdised` CLI · `dbt/` models and validation rules · `cypher/` queries Q1–Q8 ·
`tests/` pytest · `data/` input and output datasets · `reports/` validation reports · `docs/` documentation and plan.
