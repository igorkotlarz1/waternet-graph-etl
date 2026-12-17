# Architecture decision records (ADR)

> Changing an invariant from `CLAUDE.md` requires a new entry here **before** the code changes.
> Format: context, decision, consequences. Status: accepted / superseded by ADR-xxx.

### ADR-001: Pipes, pumps and valves as relationships · accepted
- Context: the Gorawski and Grochla paper models linear infrastructure as edges; EPANET treats pumps and valves as links.
- Decision: `[:PIPE]`, `[:PUMP]`, `[:VALVE]` between `:Node` vertices.
- Consequences: simple shortest paths; failure isolation as a subgraph over `PIPE` bounded by `VALVE`/`PUMP`.

### ADR-002: Validation in PostGIS before loading the graph · accepted
- Context: spatial predicates are native in PostGIS; Neo4j stores topology.
- Decision: Neo4j is loaded only from the `marts` schema.
- Consequences: the graph always passes the quality gate; graph analyses do not need to handle data errors.

### ADR-003: Validation rules as dbt tests · accepted
- Decision: every rule `Vxx` is a dbt test with `store_failures`; the catalog lives in the `validation_rules.csv` seed.
- Consequences: rule documentation comes from `dbt docs`; dbt-core 1.11 in the same venv as the pipeline.

### ADR-004: Orchestration via CLI, no Airflow · accepted
- Context: medium-difficulty, solo project; limited laptop RAM.
- Decision: Typer CLI `hdised` with a `run-all` command. Airflow is a future direction, out of scope.

### ADR-005: Georeferencing to EPSG:2180 · accepted
- Context: EPANET coordinates are arbitrary.
- Decision: affine transform to Poland CS92, parameters saved in `georef.json`.
- Consequences: tolerances in metres, QGIS preview on an OSM basemap.

### ADR-006: LLM for description and read-only access only · accepted
- Decision: the LLM neither detects nor repairs data; it writes a report from validation results and generates read-only Cypher.
- Consequences: no risk of corrupting the graph; automatic repair is out of scope.

### ADR-007: WSL2 + Docker Engine + uv environment · accepted (revised 2026-11-09)
- Decision: repository on the WSL file system (`~/projects/waternet-graph-etl`), databases in **Docker Engine installed inside the Ubuntu WSL distro** (systemd service, Compose plugin), Python via `uv`, Ollama natively on Windows.
- Revision: originally Docker Desktop with WSL integration; replaced because its WSL integration could not be enabled on the laptop and Docker Engine uses less memory on an 8 GB machine.
- Consequences: fast I/O and bind mounts, Linux paths everywhere, no Docker Desktop dependency; GPU for the LLM without CUDA setup in Docker (Ollama runs on Windows).

### ADR-008: English only · accepted (2026-11-09)
- Decision: everything is in English: code, identifiers, comments, CLI messages, documentation, commit messages. The course name is always "HDiSED".
- Supersedes the earlier convention of Polish documentation.

### ADR-009: Pipe length taken from the georeferenced geometry · accepted (2026-12-17)
- Context: academic EPANET networks are drawn schematically. In Net3 the ratio of attribute length to drawn length ranges from about 80 to 310 m per unit (median 225), so after any uniform scaling 66 of 117 pipes differ from their geometry by more than 10 %, and V08 would raise warnings on clean data.
- Decision: the georeferencing step scales the network by the median ratio, sets `length_m` of pipes to the geometric length in EPSG:2180 and keeps the original value in `length_m_epanet`.
- Consequences: the clean dataset is internally consistent, so V08 only fires on injected length errors; hydraulic lengths differ from the original model, which is acceptable because hydraulic simulation is out of scope.

