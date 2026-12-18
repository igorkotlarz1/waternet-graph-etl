import hashlib
import uuid

import psycopg
import pytest
from typer.testing import CliRunner

from etl import cli
from etl.config import Settings
from etl.extract import GeorefOptions, extract
from etl.inject import inject
from etl.load_raw import (
    RAW_COLUMNS,
    LoadError,
    export_csv,
    file_stats,
    load_raw,
    resolve_source,
)

runner = CliRunner()


@pytest.fixture(scope="module")
def data_dirs(tmp_path_factory):
    root = tmp_path_factory.mktemp("data")
    raw, injected = root / "raw", root / "injected"
    extract("Net3", raw, GeorefOptions(358900.0, 506500.0), root / "out")
    inject("Net3", 42, 0.05, None, raw, injected, valves=0.2)
    return raw, injected


# --- without a database -----------------------------------------------------------------


def test_resolve_source_clean_injected_and_explicit(data_dirs, tmp_path):
    raw, injected = data_dirs
    clean = resolve_source("Net3", None, None, raw, injected)
    assert clean.directory == raw / "Net3" and clean.seed is None and clean.params is None
    dirty = resolve_source("Net3", 42, None, raw, injected)
    assert dirty.directory == injected / "Net3" / "42"
    assert dirty.seed == 42 and dirty.params["add_valves"] == 0.2
    explicit = resolve_source("ignored", None, injected / "Net3" / "42", raw, injected)
    assert explicit.network == "Net3" and explicit.seed == 42  # taken from params.json
    assert resolve_source("some/dir/Net3.inp", None, None, raw, injected).network == "Net3"


def test_missing_files_hint_the_producing_command(tmp_path):
    with pytest.raises(LoadError, match="hdised extract --network Net9"):
        resolve_source("Net9", None, None, tmp_path, tmp_path)
    with pytest.raises(LoadError, match="hdised inject --network Net9 --seed 3"):
        resolve_source("Net9", 3, None, tmp_path, tmp_path)


def test_file_stats_counts_rows_and_hashes(data_dirs):
    raw, _ = data_dirs
    path = raw / "Net3" / "edges.csv"
    rows, sha = file_stats(path, "edges")
    assert rows == 119
    assert sha == hashlib.sha256(path.read_bytes()).hexdigest()


def test_header_must_match_raw_schema(tmp_path):
    bad = tmp_path / "nodes.csv"
    bad.write_text("node_id,node_type\n1,JUNCTION\n")
    with pytest.raises(LoadError, match="does not match the raw schema"):
        file_stats(bad, "nodes")


# --- with PostGIS (skipped when it is not reachable) ------------------------------------


@pytest.fixture(scope="module")
def test_db():
    """A throwaway database on the configured server, dropped after the module."""
    base = Settings(_env_file=None)
    try:
        admin = psycopg.connect(base.pg_conninfo, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("PostGIS is not reachable (start it with `docker compose up -d`)")
    name = f"hdised_test_{uuid.uuid4().hex[:8]}"
    with admin:
        admin.execute(f"CREATE DATABASE {name}")
    yield base.model_copy(update={"pg_db": name})
    with psycopg.connect(base.pg_conninfo, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture
def conn(test_db):
    with psycopg.connect(test_db.pg_conninfo, autocommit=True) as c:
        yield c


def _count(conn, table, run_id):
    return conn.execute(
        f"SELECT count(*) FROM raw.{table} WHERE run_id = %s", (run_id,)
    ).fetchone()[0]


def test_round_trip_is_byte_identical(conn, data_dirs):
    raw, injected = data_dirs
    for seed in (None, 42):
        src = resolve_source("Net3", seed, None, raw, injected)
        result = load_raw(conn, src)
        for table in RAW_COLUMNS:
            data = src.path(table).read_bytes()
            assert _count(conn, table, result.run_id) == data.count(b"\n") - 1
            exported = export_csv(conn, table, result.run_id)
            assert hashlib.sha256(exported).hexdigest() == result.sha256[table]
            assert exported == data


def test_runs_do_not_mix(conn, data_dirs):
    raw, injected = data_dirs
    first = load_raw(conn, resolve_source("Net3", None, None, raw, injected))
    before = export_csv(conn, "edges", first.run_id)
    second = load_raw(conn, resolve_source("Net3", 42, None, raw, injected))
    assert second.run_id > first.run_id
    assert export_csv(conn, "edges", first.run_id) == before  # earlier run untouched
    assert _count(conn, "nodes", first.run_id) == 97
    assert _count(conn, "nodes", second.run_id) == second.rows["nodes"] > 97
    run = conn.execute(
        "SELECT network, seed, nodes_rows, edges_rows, edges_sha256, params->>'add_valves' "
        "FROM raw.runs WHERE run_id = %s",
        (second.run_id,),
    ).fetchone()
    assert run == (
        "Net3",
        42,
        second.rows["nodes"],
        second.rows["edges"],
        second.sha256["edges"],
        "0.2",
    )


def test_raw_keeps_injected_errors_as_received(conn, data_dirs):
    raw, injected = data_dirs
    result = load_raw(conn, resolve_source("Net3", 42, None, raw, injected))
    dup = conn.execute(
        "SELECT count(*) FROM (SELECT edge_id FROM raw.edges WHERE run_id = %s "
        "GROUP BY edge_id HAVING count(*) > 1) d",
        (result.run_id,),
    ).fetchone()[0]
    assert dup > 0  # duplicate records (V01) are not rejected by the raw layer
    truth = (injected / "Net3" / "42" / "ground_truth.csv").read_text().splitlines()
    v02 = [line.split(",")[1] for line in truth[1:] if ",V02," in line]
    for edge_id in v02:  # empty to_node (V02) arrives as NULL, not as an empty string
        row = conn.execute(
            "SELECT count(*) FROM raw.edges WHERE run_id = %s AND edge_id = %s AND to_node IS NULL",
            (result.run_id, edge_id),
        ).fetchone()[0]
        assert row == 1, edge_id


def test_failed_load_leaves_no_trace(conn, data_dirs, tmp_path):
    raw, _ = data_dirs
    broken = tmp_path / "Broken"
    broken.mkdir()
    (broken / "nodes.csv").write_bytes((raw / "Net3" / "nodes.csv").read_bytes())
    edges = (raw / "Net3" / "edges.csv").read_text().splitlines(keepends=True)
    edges[5] = "1,PIPE,only,four\n"  # too few columns: COPY fails after the run row exists
    (broken / "edges.csv").write_text("".join(edges))
    load_raw(conn, resolve_source("Net3", None, None, raw, raw))  # make sure the schema exists
    runs_before = conn.execute("SELECT count(*) FROM raw.runs").fetchone()[0]
    nodes_before = conn.execute("SELECT count(*) FROM raw.nodes").fetchone()[0]
    with pytest.raises(psycopg.Error):
        load_raw(conn, resolve_source("x", None, broken))
    assert conn.execute("SELECT count(*) FROM raw.runs").fetchone()[0] == runs_before
    assert conn.execute("SELECT count(*) FROM raw.nodes").fetchone()[0] == nodes_before


def test_cli_load_raw(test_db, data_dirs, monkeypatch):
    raw, injected = data_dirs
    monkeypatch.setenv("PG_DB", test_db.pg_db)
    args = ["load-raw", "--seed", "42", "--raw-dir", str(raw), "--injected-dir", str(injected)]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert "Loaded as run_id" in result.output and "raw.edges" in result.output


def test_cli_load_raw_errors(data_dirs, monkeypatch, tmp_path):
    raw, _ = data_dirs
    missing = runner.invoke(cli.app, ["load-raw", "--raw-dir", str(tmp_path)])
    assert missing.exit_code == 1 and "hdised extract" in missing.output
    monkeypatch.setenv("PG_PORT", "1")  # nothing listens there
    down = runner.invoke(cli.app, ["load-raw", "--raw-dir", str(raw)])
    assert down.exit_code == 1 and "docker compose up -d" in down.output
