"""Session 11: loading `marts` into Neo4j, idempotency and reconciliation.

The graph tests need PostGIS and Neo4j and are skipped without them. They reset the
Neo4j database (`MATCH (n) DETACH DELETE n`): the graph is derived data and is rebuilt
by `hdised load-graph`.
"""

import psycopg
import pytest
from typer.testing import CliRunner

from etl import cli
from etl.load_graph import (
    Check,
    LoadGraphError,
    ReconciliationError,
    count_components,
    load_graph,
    reconcile,
)
from etl.transform import transform

runner = CliRunner()


# --- unit tests (no database) ---------------------------------------------------------


def test_count_components():
    assert count_components([], []) == 0
    assert count_components(["a", "b", "c"], []) == 3
    assert count_components(["a", "b", "c", "d"], [("a", "b"), ("c", "b")]) == 2
    # direction, parallel edges and self-loops do not matter
    assert count_components(["a", "b"], [("b", "a"), ("a", "b"), ("a", "a")]) == 1


def test_length_check_compares_unrounded_sums():
    # rounding both sums first would put them 0.001 apart and fail a matching graph
    assert Check("length", 12345.67749999, 12345.67750001, 0.001).ok
    assert not Check("length", 12345.0, 12345.0011, 0.001).ok


# --- fixtures -------------------------------------------------------------------------


@pytest.fixture(scope="module")
def graph(warehouse):
    """Settings for the throwaway warehouse and the (reset) Neo4j database."""
    from neo4j import GraphDatabase
    from neo4j.exceptions import AuthError, ServiceUnavailable

    auth = (warehouse.neo4j_user, warehouse.neo4j_password.get_secret_value())
    driver = GraphDatabase.driver(warehouse.neo4j_uri, auth=auth, connection_timeout=3)
    try:
        driver.verify_connectivity()
    except (ServiceUnavailable, AuthError, OSError):
        driver.close()
        pytest.skip("Neo4j is not reachable (start it with `docker compose up -d`)")
    driver.execute_query("MATCH (n) DETACH DELETE n")
    yield warehouse, driver
    driver.execute_query("MATCH (n) DETACH DELETE n")
    driver.close()


def _snapshot(driver) -> tuple[list, list]:
    nodes, _, _ = driver.execute_query(
        "MATCH (n) RETURN labels(n) AS labels, properties(n) AS props ORDER BY n.id"
    )
    rels, _, _ = driver.execute_query(
        "MATCH (a)-[r]->(b) RETURN type(r) AS type, a.id AS a, b.id AS b, "
        "properties(r) AS props ORDER BY r.id"
    )
    return (
        [(sorted(r["labels"]), _plain(r["props"])) for r in nodes],
        [(r["type"], r["a"], r["b"], _plain(r["props"])) for r in rels],
    )


def _plain(props: dict) -> dict:
    return {k: (tuple(v) if hasattr(v, "srid") else v) for k, v in props.items()}


def _marts_counts(settings) -> tuple[dict, dict, float]:
    with psycopg.connect(settings.pg_conninfo) as conn:
        labels = dict(conn.execute("select label, count(*) from marts.graph_nodes group by 1"))
        types = dict(conn.execute("select edge_type, count(*) from marts.graph_edges group by 1"))
        (length,) = conn.execute("select sum(length_m) from marts.graph_edges").fetchone()
    return labels, types, float(length)


# --- loading --------------------------------------------------------------------------


def test_load_is_idempotent_and_matches_marts(graph, runs):
    settings, driver = graph
    _, dirty = runs
    transform(settings, dirty)

    first = load_graph(settings, dirty, batch_size=7)
    snap = _snapshot(driver)
    second = load_graph(settings, batch_size=1000)
    assert _snapshot(driver) == snap
    assert second.deleted_nodes == 0 and second.deleted_edges == 0
    assert first.reconciliation.ok and second.reconciliation.ok

    labels, types, length = _marts_counts(settings)
    assert {k: v for k, v in first.nodes.items() if v} == labels
    assert {k: v for k, v in first.edges.items() if v} == types
    (total,) = driver.execute_query("MATCH ()-[r]->() RETURN sum(r.length_m) AS s").records[0]
    assert total == pytest.approx(length, abs=1e-3)

    # graph model: one type label per :Node, pipes/pumps/valves are relationships
    records, _, _ = driver.execute_query("MATCH (n) RETURN labels(n) AS l")
    for rec in records:
        assert "Node" in rec["l"] and len(rec["l"]) == 2
    records, _, _ = driver.execute_query("MATCH ()-[r]->() RETURN DISTINCT type(r) AS t")
    assert {r["t"] for r in records} <= {"PIPE", "PUMP", "VALVE"}

    # constraints: Node.id and the id of each relationship type are unique
    records, _, _ = driver.execute_query(
        "SHOW CONSTRAINTS YIELD labelsOrTypes, properties, type "
        "WHERE type IN ['UNIQUENESS', 'RELATIONSHIP_UNIQUENESS'] "
        "RETURN labelsOrTypes[0] AS target, properties AS props"
    )
    assert {(r["target"], tuple(r["props"])) for r in records} >= {
        ("Node", ("id",)),
        ("PIPE", ("id",)),
        ("PUMP", ("id",)),
        ("VALVE", ("id",)),
    }

    # properties: provenance, warnings and a cartesian location in EPSG:2180 metres
    rec = driver.execute_query(
        "MATCH (n:Node) RETURN n.run_id AS run, n.location AS loc, n.x AS x, n.y AS y, "
        "n.warning_rules AS rules LIMIT 1"
    ).records[0]
    assert rec["run"] == dirty
    assert rec["loc"].srid == 7203
    assert (rec["loc"].x, rec["loc"].y) == (rec["x"], rec["y"])
    assert isinstance(rec["rules"], list)
    warned = driver.execute_query(
        "MATCH ()-[r]->() WHERE r.has_warning RETURN count(r) AS n, "
        "min(size(r.warning_rules)) AS k, count(r.geom_wkt) AS wkt"
    ).records[0]
    with psycopg.connect(settings.pg_conninfo) as conn:
        (expected,) = conn.execute(
            "select count(*) from marts.graph_edges where has_warning"
        ).fetchone()
    assert warned["n"] == expected > 0
    assert warned["k"] >= 1 and warned["wkt"] == warned["n"]


def test_switching_runs_removes_stale_objects(graph, runs):
    settings, driver = graph
    clean, dirty = runs
    transform(settings, dirty)
    load_graph(settings)
    transform(settings, clean)
    result = load_graph(settings)

    assert result.run_id == clean
    assert result.deleted_nodes > 0 and result.deleted_edges > 0
    stale = driver.execute_query(
        "MATCH (n) WHERE n.run_id <> $run RETURN count(n) AS n", run=clean
    ).records[0]["n"]
    stale += driver.execute_query(
        "MATCH ()-[r]->() WHERE r.run_id <> $run RETURN count(r) AS n", run=clean
    ).records[0]["n"]
    assert stale == 0
    assert result.reconciliation.ok
    components = next(c for c in result.reconciliation.checks if c.name == "connected components")
    assert components.neo4j == 1  # clean Net3 is one connected network


def test_reload_repairs_a_tampered_graph(graph, runs):
    settings, driver = graph
    clean, _ = runs
    transform(settings, clean)
    load_graph(settings)
    snap = _snapshot(driver)

    # a wrong type label, a foreign node, a relationship with wrong ends, a lost property
    driver.execute_query("MATCH (n:Junction) WITH n LIMIT 1 SET n:Tank")
    driver.execute_query(
        "MATCH (a)-[r:PIPE]->(b) WITH a, r, b LIMIT 1 "
        "MATCH (c:Node) WHERE c <> a AND c <> b "
        "WITH r, a, c, properties(r) AS props LIMIT 1 "
        "DELETE r CREATE (a)-[r2:PIPE]->(c) SET r2 = props"
    )
    driver.execute_query(
        "CREATE (:Node:Junction {id: 'ghost', run_id: $run})-[:PIPE {id: 'ghost-pipe', "
        "run_id: $run}]->(:Node:Junction {id: 'ghost-2', run_id: $run})",
        run=clean,
    )
    driver.execute_query("MATCH ()-[r:PIPE]->() WITH r LIMIT 1 REMOVE r.length_m")
    assert not reconcile(settings).ok

    result = load_graph(settings)
    assert result.deleted_nodes == 2  # ghost, ghost-2
    assert result.deleted_edges == 2  # ghost-pipe and the moved pipe
    assert _snapshot(driver) == snap


def test_reconcile_reports_each_mismatch(graph, runs):
    settings, driver = graph
    clean, _ = runs
    transform(settings, clean)
    load_graph(settings)
    driver.execute_query("MATCH ()-[r:PIPE]->() WITH r LIMIT 1 DELETE r")
    rec = reconcile(settings)
    failed = {c.name for c in rec.checks if not c.ok}
    assert {"relationships :PIPE", "length_m sum :PIPE"} <= failed
    assert not any(name.startswith("nodes") for name in failed)
    assert not any("PUMP" in name or "VALVE" in name for name in failed)


def test_cli_load_graph_exits_1_on_reconciliation_mismatch(graph, runs, monkeypatch):
    settings, _ = graph
    clean, _ = runs
    transform(settings, clean)
    monkeypatch.setenv("PG_DB", settings.pg_db)

    result = runner.invoke(cli.app, ["load-graph", "--batch-size", "50"])
    assert result.exit_code == 0, result.output
    assert f"Loaded run {clean} (Net3)" in result.output
    assert "Graph matches marts." in result.output

    import etl.load_graph as lg

    real = lg._write_edges

    def drop_one(session, edges, batch_size):
        return real(session, edges[1:], batch_size)

    monkeypatch.setattr(lg, "_write_edges", drop_one)
    # the first load created every relationship; start from an empty graph
    graph[1].execute_query("MATCH (n) DETACH DELETE n")
    result = runner.invoke(cli.app, ["load-graph"])
    assert result.exit_code == 1
    assert "FAIL" in result.output
    with pytest.raises(ReconciliationError) as exc:
        load_graph(settings)
    assert not exc.value.reconciliation.ok
    # the failed load was rolled back: the graph is still empty
    assert graph[1].execute_query("MATCH (n) RETURN count(n) AS n").records[0]["n"] == 0


def test_failed_load_keeps_the_previous_graph(graph, runs, monkeypatch):
    settings, driver = graph
    clean, dirty = runs
    transform(settings, clean)
    load_graph(settings)
    snap = _snapshot(driver)

    import etl.load_graph as lg

    real = lg._write_edges
    monkeypatch.setattr(lg, "_write_edges", lambda tx, edges, size: real(tx, edges[1:], size))
    transform(settings, dirty)
    with pytest.raises(ReconciliationError):
        load_graph(settings)
    assert _snapshot(driver) == snap  # still the clean run, nothing half-loaded


def test_reload_removes_objects_outside_the_model(graph, runs):
    settings, driver = graph
    clean, _ = runs
    transform(settings, clean)
    load_graph(settings)
    snap = _snapshot(driver)
    driver.execute_query(
        "CREATE (:Junction {id: 'label-only', run_id: $run}), (:Node:Junction {run_id: $run}), "
        "(:Note {text: 'hello'})",
        run=clean,
    )
    driver.execute_query(
        "MATCH (a:Node), (b:Node) WHERE a.id < b.id WITH a, b LIMIT 1 "
        "CREATE (a)-[:NEAR {run_id: $run}]->(b), (a)-[:PIPE {run_id: $run}]->(b)",
        run=clean,
    )
    rec = reconcile(settings)
    failed = {c.name for c in rec.checks if not c.ok}
    assert {"nodes (total)", "relationships (total)"} <= failed

    result = load_graph(settings)
    assert result.deleted_nodes == 3 and result.deleted_edges == 2
    assert _snapshot(driver) == snap


def test_load_graph_refuses_marts_with_two_runs(graph, runs):
    settings, _ = graph
    clean, dirty = runs
    transform(settings, clean)
    with psycopg.connect(settings.pg_conninfo, autocommit=True) as conn:
        conn.execute(
            "update marts.graph_edges set run_id = %s "
            "where edge_id = (select min(edge_id) from marts.graph_edges)",
            (dirty,),
        )
    with pytest.raises(LoadGraphError, match="more than one run"):
        load_graph(settings)


def test_load_graph_checks_the_expected_run(graph, runs, monkeypatch):
    settings, _ = graph
    clean, dirty = runs
    transform(settings, clean)
    with pytest.raises(LoadGraphError, match=f"marts holds run {clean}"):
        load_graph(settings, dirty)
    monkeypatch.setenv("PG_DB", settings.pg_db)
    result = runner.invoke(cli.app, ["load-graph", "--run-id", str(dirty)])
    assert result.exit_code == 1


def test_load_graph_without_marts(graph, monkeypatch):
    settings, _ = graph
    base = settings.model_copy(update={"pg_db": "hdised"})
    with psycopg.connect(base.pg_conninfo, autocommit=True) as admin:
        admin.execute("DROP DATABASE IF EXISTS hdised_test_empty WITH (FORCE)")
        admin.execute("CREATE DATABASE hdised_test_empty")
    try:
        empty = settings.model_copy(update={"pg_db": "hdised_test_empty"})
        with pytest.raises(LoadGraphError, match="marts does not exist"):
            load_graph(empty)
    finally:
        with psycopg.connect(base.pg_conninfo, autocommit=True) as admin:
            admin.execute("DROP DATABASE IF EXISTS hdised_test_empty WITH (FORCE)")


def test_cli_load_graph_reports_unreachable_neo4j(graph, runs, monkeypatch):
    settings, _ = graph
    clean, _ = runs
    transform(settings, clean)
    monkeypatch.setenv("PG_DB", settings.pg_db)
    monkeypatch.setenv("NEO4J_URI", "bolt://localhost:1")
    result = runner.invoke(cli.app, ["load-graph"])
    assert result.exit_code == 1
    assert "Cannot connect to Neo4j" in result.output
