# Progress

> Updated by `/end-session`. Newest entry on top.

## Status

| Session | State | Date |
|---|---|---|
| 1 | done | 2026-12-17 |
| 2 | to do | |

## Later

- (empty)

## Session log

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
