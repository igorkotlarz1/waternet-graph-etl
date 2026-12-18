"""Session 12: demonstration queries Q1-Q8 (`cypher/`, `etl/queries.py`, `hdised queries`).

The graph tests need PostGIS and Neo4j with APOC and GDS and are skipped without them.
They reset the Neo4j database (see `graph` in conftest.py).
"""

from pathlib import Path

import psycopg
import pytest
from typer.testing import CliRunner

from etl import cli
from etl.load_graph import count_components, load_graph, read_marts
from etl.queries import (
    CYPHER_DIR,
    QueriesError,
    V15Check,
    _drop_projection,
    format_value,
    load_queries,
    markdown_table,
    parse_query,
    run_queries,
    text_table,
)
from etl.transform import transform

runner = CliRunner()


# --- unit tests (no database) ---------------------------------------------------------


def test_repository_has_q1_to_q8_with_descriptions():
    queries = load_queries()
    assert [q.name for q in queries] == [f"Q{i}" for i in range(1, 9)]
    for q in queries:
        assert q.title and len(q.proves) > 20, q.name
    by_name = {q.name: q for q in queries}
    assert len(by_name["Q4"].statements) == 2  # drop, then project
    assert set(by_name["Q3"].params) == {"node_id"}
    assert set(by_name["Q5"].params) == {"consumer_id"}
    assert set(by_name["Q7"].params) == {"pipe_id"}
    assert "apoc.path.subgraphNodes" in by_name["Q7"].cypher
    assert "gds.wcc" in by_name["Q6"].cypher


def test_parse_query_rejects_bad_files(tmp_path):
    bad_name = tmp_path / "count.cypher"
    bad_name.write_text("// Q1: x\n// Proves: y\nRETURN 1\n")
    with pytest.raises(QueriesError, match=r"named qN\.cypher"):
        parse_query(bad_name)
    no_proves = tmp_path / "q1.cypher"
    no_proves.write_text("// Q1: count\nRETURN 1\n")
    with pytest.raises(QueriesError, match="Proves"):
        parse_query(no_proves)
    empty = tmp_path / "q2.cypher"
    empty.write_text("// Q2: nothing\n// Proves: nothing at all here\n")
    with pytest.raises(QueriesError, match="no Cypher"):
        parse_query(empty)


def test_parse_query_reads_params_and_statements(tmp_path):
    path = tmp_path / "q9.cypher"
    path.write_text(
        "// Q9: Two steps\n// Proves: statements split on a trailing semicolon\n"
        "// @param x = RETURN 41 + 1\n"
        "RETURN 'a;b' AS s;\nRETURN $x AS x\n"
    )
    q = parse_query(path)
    assert (q.number, q.title) == (9, "Two steps")
    assert q.params == {"x": "RETURN 41 + 1"}
    assert q.statements == ("RETURN 'a;b' AS s", "RETURN $x AS x")


def test_formatting():
    assert format_value(None) == ""
    assert format_value(True) == "true"
    assert format_value(3136.4321) == "3136.43"
    assert format_value(["V1", "V2"]) == "V1, V2"
    table = text_table(["a", "b"], [[1, "x"], [22, None]])
    assert table.splitlines()[0] == "a   b"
    assert "(no rows)" in text_table(["a"], [])
    assert "... 1 more row(s)" in text_table(["a"], [[1], [2]], max_rows=1)
    assert markdown_table(["a"], [["x|y"]]).splitlines()[2] == "| x\\|y |"
    assert markdown_table(["a"], []) == "_No rows._"


def _check(**kw) -> V15Check:
    base = dict(
        graph_components=1,
        graph_without_source=0,
        graph_has_source=True,
        v15_without_source=0,
        v15_has_source=True,
        staging_run=1,
        quarantined=0,
    )
    return V15Check(**(base | kw))


def test_v15_check_compares_components_without_source():
    # two supplied parts are 2 WCC components but one `source` group in V15: still a match
    assert _check(graph_components=2).ok
    assert _check(graph_components=3, graph_without_source=1, v15_without_source=1).ok
    assert not _check(graph_components=2, graph_without_source=1).ok
    assert not _check(graph_has_source=False, graph_without_source=1, v15_without_source=1).ok
    # after quarantine the numbers are shown, not judged
    assert _check(graph_without_source=4, quarantined=10).ok


def test_drop_projection_ignores_missing_gds():
    from neo4j.exceptions import ClientError

    class Session:
        def run(self, *_a, **_k):
            raise ClientError("There is no procedure with the name `gds.graph.drop`")

    _drop_projection(Session())  # no exception


# --- graph tests ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def gds_graph(graph):
    settings, driver = graph
    from neo4j.exceptions import ClientError

    try:
        driver.execute_query("RETURN gds.version() AS g, apoc.version() AS a")
    except ClientError:
        pytest.skip("Neo4j has no APOC or GDS plugin")
    return settings, driver


def _result(report, name):
    return next(r for r in report.results if r.query.name == name)


def _rows(result) -> list[dict]:
    return [dict(zip(result.columns, row, strict=True)) for row in result.rows]


def _graph_state(driver) -> tuple:
    nodes = driver.execute_query(
        "MATCH (n) RETURN n.id AS id, labels(n) AS l, properties(n) AS p ORDER BY id"
    ).records
    rels = driver.execute_query(
        "MATCH ()-[r]->() RETURN r.id AS id, type(r) AS t, properties(r) AS p ORDER BY id"
    ).records
    return (
        [(r["id"], sorted(r["l"]), sorted(r["p"])) for r in nodes],
        [(r["id"], r["t"], sorted(r["p"].items())) for r in rels],
    )


def test_queries_on_clean_net3(gds_graph, runs):
    settings, driver = gds_graph
    clean, _ = runs
    transform(settings, clean)
    load_graph(settings)
    before = _graph_state(driver)

    report = run_queries(settings)
    assert report.ok, [(r.query.name, r.error) for r in report.results if r.error]
    assert report.run_id == clean and report.network == "Net3"
    assert len(report.results) == 8

    # Q1 equals marts
    with psycopg.connect(settings.pg_conninfo) as conn:
        labels = dict(conn.execute("select label, count(*) from marts.graph_nodes group by 1"))
        types = dict(conn.execute("select edge_type, count(*) from marts.graph_edges group by 1"))
        (length,) = conn.execute("select sum(length_m) from marts.graph_edges").fetchone()
    q1 = _rows(_result(report, "Q1"))
    assert {r["name"]: r["count"] for r in q1 if r["kind"] == "node"} == labels
    assert {r["name"]: r["count"] for r in q1 if r["kind"] == "relationship"} == types
    assert sum(r["length_m"] for r in q1 if r["kind"] == "relationship") == pytest.approx(
        length, abs=0.01
    )

    assert _result(report, "Q2").rows == []  # no isolated node
    q3 = _rows(_result(report, "Q3"))
    assert q3  # the busiest node has neighbours
    assert all(r["hops"] == len(r["via"]) for r in q3)  # via is a shortest path
    q4 = _rows(_result(report, "Q4"))[0]
    assert q4["nodeCount"] == sum(labels.values())
    assert q4["relationshipCount"] == 2 * sum(types.values())  # undirected
    q5 = _rows(_result(report, "Q5"))[0]
    assert q5["source"] in {"Lake", "River", "1", "2", "3"} and q5["length_m"] > 0
    assert q5["path"][0] == q5["source"] and q5["path"][-1] == q5["consumer"]

    # Q6 = V15: one component, none without a source, same as staging.int_components
    q6 = _rows(_result(report, "Q6"))[0]
    assert (q6["components"], q6["components_without_source"]) == (1, 0)
    assert report.v15 is not None and report.v15.comparable and report.v15.ok
    assert (report.v15.v15_without_source, report.v15.v15_has_source) == (0, True)

    # Q7 without valves: no error, nothing to close
    q7 = _rows(_result(report, "Q7"))[0]
    assert q7["valves_to_close"] == []

    assert len(_result(report, "Q8").rows) == 10

    # read-only: the graph is unchanged and the projection is dropped
    assert _graph_state(driver) == before
    graphs = driver.execute_query("CALL gds.graph.list() YIELD graphName RETURN graphName")
    assert graphs.records == []


def test_queries_on_data_with_valves(gds_graph, runs):
    settings, _ = gds_graph
    _, dirty = runs  # injected with --add-valves 0.2
    transform(settings, dirty)
    load_graph(settings)
    report = run_queries(settings)
    assert all(r.error is None for r in report.results)

    q7 = _rows(_result(report, "Q7"))[0]
    assert q7["valves_to_close"], "Q7 must find valves on data built with --add-valves"
    assert all(v.startswith("V") for v in q7["valves_to_close"])
    assert q7["segment_nodes"] >= 2

    # quarantine changes the topology, so Q6 is compared with marts, not with staging
    marts = read_marts(settings)
    expected = count_components(
        (n["id"] for n in marts.nodes), ((e["from"], e["to"]) for e in marts.edges)
    )
    assert _rows(_result(report, "Q6"))[0]["components"] == expected
    assert report.v15 is not None and not report.v15.comparable and report.v15.ok

    # a parameter on the command line replaces the default
    pipe = _rows(_result(report, "Q7"))[0]["pipe"]
    other = next(e["id"] for e in marts.edges if e["type"] == "PIPE" and e["id"] != pipe)
    again = run_queries(settings, {"pipe_id": other}, check_v15=False)
    assert _rows(_result(again, "Q7"))[0]["pipe"] == other
    with pytest.raises(QueriesError, match="Unknown parameter"):
        run_queries(settings, {"pipeid": "1"})


def test_queries_run_read_only(gds_graph, runs, tmp_path):
    settings, driver = gds_graph
    clean, _ = runs
    transform(settings, clean)
    load_graph(settings)
    (tmp_path / "q1.cypher").write_text(
        "// Q1: Write attempt\n// Proves: queries cannot change the graph\n"
        "CREATE (:Node {id: 'intruder'})\n"
    )
    report = run_queries(settings, query_dir=tmp_path, check_v15=False)
    assert report.results[0].error and not report.ok
    found = driver.execute_query("MATCH (n {id: 'intruder'}) RETURN count(n) AS n")
    assert found.records[0]["n"] == 0


def test_cli_queries(gds_graph, runs, monkeypatch, tmp_path):
    settings, driver = gds_graph
    clean, _ = runs
    transform(settings, clean)
    load_graph(settings)
    monkeypatch.setenv("PG_DB", settings.pg_db)
    out = tmp_path / "reports" / "queries.md"

    result = runner.invoke(cli.app, ["queries", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert (
        "Q6 vs V15: 1 component(s) in Neo4j, 0 without a source; "
        "V15 (staging): 0 component(s) without a source (match)."
    ) in result.output
    text = out.read_text()
    assert f"run **{clean}**" in text
    for i in range(1, 9):
        assert f"## Q{i}: " in text
    assert text.count("**What it proves:**") == 8
    assert text.count("```cypher") == 8

    result = runner.invoke(cli.app, ["queries", "--out", str(out), "--param", "pipe_id"])
    assert result.exit_code == 1 and "name=value" in result.output

    driver.execute_query("MATCH (n) DETACH DELETE n")
    result = runner.invoke(cli.app, ["queries", "--out", str(out)])
    assert result.exit_code == 1 and "graph is empty" in result.output


def test_queries_need_a_transformed_staging(gds_graph, runs):
    settings, _ = gds_graph
    clean, _ = runs
    transform(settings, clean)
    load_graph(settings)
    with psycopg.connect(settings.pg_conninfo, autocommit=True) as conn:
        conn.execute("drop table staging.int_components cascade")
    try:
        with pytest.raises(QueriesError, match="run `hdised transform` first"):
            run_queries(settings)
    finally:
        transform(settings, clean)


def test_cypher_dir_is_the_repository_folder():
    repo = Path(__file__).resolve().parent.parent
    assert repo / "cypher" == CYPHER_DIR
