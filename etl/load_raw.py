"""Load extracted or injected CSV files into the PostGIS `raw` schema (Session 6).

Each load is one transaction: a new row in `raw.runs` (with row counts and SHA-256 of
both files) and the CSV rows copied verbatim into `raw.nodes` / `raw.edges` with that
`run_id`. Columns are text, so the raw layer keeps the files exactly as received; dbt
casts and validates them in `staging`. Raw data is never updated or deleted by the ETL.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

RAW_DDL = Path(__file__).with_name("sql") / "raw.sql"
COPY_BLOCK = 1 << 16

RAW_COLUMNS: dict[str, tuple[str, ...]] = {
    "nodes": ("node_id", "node_type", "elevation_m", "base_demand_lps", "geom_wkt"),
    "edges": (
        "edge_id",
        "edge_type",
        "from_node",
        "to_node",
        "length_m",
        "length_m_epanet",
        "diameter_mm",
        "roughness",
        "status",
        "valve_type",
        "geom_wkt",
    ),
}


class LoadError(ValueError):
    """Raised for missing or malformed input files."""


@dataclass(frozen=True)
class SourceFiles:
    """The CSV pair of one dataset and what is known about it."""

    directory: Path
    network: str
    seed: int | None
    params: dict | None

    def path(self, table: str) -> Path:
        return self.directory / f"{table}.csv"


@dataclass(frozen=True)
class LoadResult:
    run_id: int
    source: SourceFiles
    rows: dict[str, int]
    sha256: dict[str, str]


def resolve_source(
    network: str = "Net3",
    seed: int | None = None,
    source: Path | None = None,
    raw_dir: Path = Path("data/raw"),
    injected_dir: Path = Path("data/injected"),
) -> SourceFiles:
    """Pick the directory to load: `source`, else injected `<net>/<seed>`, else raw `<net>`."""
    from etl.inject import network_name

    name = network_name(network)
    if source is not None:
        directory = Path(source)
    elif seed is not None:
        directory = Path(injected_dir) / name / str(seed)
    else:
        directory = Path(raw_dir) / name

    missing = [
        str(directory / f"{t}.csv") for t in RAW_COLUMNS if not (directory / f"{t}.csv").is_file()
    ]
    if missing:
        hint = (
            f"hdised inject --network {name} --seed {seed}"
            if seed is not None and source is None
            else f"hdised extract --network {name}"
        )
        raise LoadError(f"Missing {', '.join(missing)}. Run `{hint}` first.")

    params = None
    params_path = directory / "params.json"
    if params_path.is_file():
        params = json.loads(params_path.read_text(encoding="utf-8"))
        name = params.get("network", name)
        seed = params.get("seed", seed)
    return SourceFiles(directory, name, seed, params)


def file_stats(path: Path, table: str) -> tuple[int, str]:
    """Check the header against the raw schema; return (data rows, SHA-256 of the file)."""
    expected = list(RAW_COLUMNS[table])
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header != expected:
            raise LoadError(
                f"{path}: header {header} does not match the raw schema {expected}. "
                "Load files written by `hdised extract` (georeferenced) or `hdised inject`."
            )
        rows = sum(1 for _ in reader)
    return rows, hashlib.sha256(path.read_bytes()).hexdigest()


def ensure_schema(conn) -> None:
    """Create the raw tables if they do not exist (the init script only runs on a new volume)."""
    conn.execute(RAW_DDL.read_text(encoding="utf-8"))


def _copy(conn, path: Path, table: str, run_id: int) -> int:
    """COPY the CSV into a temporary table, then insert it with the run_id; return row count."""
    columns = ", ".join(RAW_COLUMNS[table])
    stage = f"load_{table}"
    typed = ", ".join(f"{c} text" for c in RAW_COLUMNS[table])
    # The identity column numbers the rows in file order while COPY streams them in.
    conn.execute(
        f"CREATE TEMP TABLE {stage} (line_no integer GENERATED ALWAYS AS IDENTITY, {typed}) "
        "ON COMMIT DROP"
    )
    with conn.cursor() as cur:
        copy_sql = f"COPY {stage} ({columns}) FROM STDIN WITH (FORMAT csv, HEADER true)"
        with cur.copy(copy_sql) as cp, path.open("rb") as fh:
            while block := fh.read(COPY_BLOCK):
                cp.write(block)
        cur.execute(
            f"INSERT INTO raw.{table} (run_id, line_no, {columns}) "
            f"SELECT %s, line_no, {columns} FROM {stage}",
            (run_id,),
        )
        return cur.rowcount


def load_raw(conn, source: SourceFiles) -> LoadResult:
    """Load both CSV files as a new run in one transaction and return its run_id."""
    stats = {t: file_stats(source.path(t), t) for t in RAW_COLUMNS}
    with conn.transaction():
        ensure_schema(conn)
        run_id = conn.execute(
            """
            INSERT INTO raw.runs (network, seed, source_dir, nodes_rows, edges_rows,
                                  nodes_sha256, edges_sha256, params)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            RETURNING run_id
            """,
            (
                source.network,
                source.seed,
                str(source.directory),
                stats["nodes"][0],
                stats["edges"][0],
                stats["nodes"][1],
                stats["edges"][1],
                json.dumps(source.params) if source.params is not None else None,
            ),
        ).fetchone()[0]
        for table in RAW_COLUMNS:
            copied = _copy(conn, source.path(table), table, run_id)
            if copied != stats[table][0]:  # a quoted newline or similar would show up here
                raise LoadError(
                    f"{source.path(table)}: {stats[table][0]} rows in the file, {copied} loaded"
                )
    log.info("Loaded %s as run %d", source.directory, run_id)
    return LoadResult(
        run_id,
        source,
        {t: s[0] for t, s in stats.items()},
        {t: s[1] for t, s in stats.items()},
    )


def export_csv(conn, table: str, run_id: int) -> bytes:
    """The rows of one run as CSV, in load order, in the format they were loaded from."""
    columns = ", ".join(RAW_COLUMNS[table])
    query = (
        f"COPY (SELECT {columns} FROM raw.{table} WHERE run_id = {int(run_id)} ORDER BY line_no) "
        "TO STDOUT WITH (FORMAT csv, HEADER true)"
    )
    out = bytearray()
    with conn.cursor() as cur, cur.copy(query) as cp:
        for block in cp:
            out += block
    return bytes(out)
