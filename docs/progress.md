# Progress

> Updated by `/end-session`. Newest entry on top.

## Status

| Session | State | Date |
|---|---|---|
| 1 | done | 2026-12-17 |
| 2 | done | 2026-12-17 |
| 3 | to do | |

## Later

- Net3 pipes `20`, `40`, `50` (tank connections) have roughness 199 and diameter 2514.6 mm, outside the V04 ranges (roughness 50–150, DN 20–2000 mm). Before Session 7, decide whether to widen the V04 ranges or treat them as known exceptions, otherwise clean Net3 will not reach 0 violations.
- `wntr` 1.5.0 imports `six` without declaring it as a dependency; `six` is listed explicitly in `pyproject.toml`. Drop it once WNTR fixes its metadata.

## Session log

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
