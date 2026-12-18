"""Quality gate, marts and report (Session 10)."""

import csv
import json

import psycopg
import pyogrio
import pytest
from typer.testing import CliRunner

from etl import cli
from etl.report import (
    GPKG_LAYERS,
    ReportData,
    ReportError,
    render_html,
    rule_catalog,
    summarize,
    write_gpkg,
    write_report,
)
from etl.transform import DBT_STEPS, GateSummary, transform

runner = CliRunner()


# --- without a database -----------------------------------------------------------------


def _fake_data() -> ReportData:
    issues = [
        {
            "run_id": 7,
            "rule_id": "V01",
            "severity": "ERROR",
            "check_name": "v01_unique_edge_id",
            "object_type": "edge",
            "object_id": "p1",
            "line_no": line,
            "details": {"column": "edge_id", "value": "p1"},
            "geom_wkt": "LINESTRING (0 0, 1 1)",
        }
        for line in (3, 9)
    ] + [
        {
            "run_id": 7,
            "rule_id": "V12",
            "severity": "WARNING",
            "check_name": "v12_isolated_node",
            "object_type": "node",
            "object_id": "<n&1>",
            "line_no": None,
            "details": {},
            "geom_wkt": None,
        }
    ]
    quarantine = [
        {
            "object_type": "edge",
            "object_id": "p1",
            "reason": "error",
            "rule_ids": ["V01"],
            "related_nodes": [],
            "geom_wkt": "LINESTRING (0 0, 1 1)",
        }
    ]
    gate = GateSummary(
        7, "Net3", {"node": 2, "edge": 3}, {"node": 0, "edge": 1}, 0, {"node": 2, "edge": 2},
        {"node": 1, "edge": 0},
    )  # fmt: skip
    return ReportData(gate, summarize(rule_catalog(), issues, quarantine), issues, quarantine)


def test_gate_runs_after_the_rule_tests():
    steps = [(cmd, sel) for cmd, sel in DBT_STEPS]
    assert steps.index(("run", ("--select", "tag:gate"))) > steps.index(
        ("test", ("--exclude", "tag:gate"))
    )
    assert steps[-1] == ("test", ("--select", "tag:gate"))


def test_summary_covers_every_rule():
    data = _fake_data()
    by_rule = {r.rule_id: r for r in data.rules}
    assert list(by_rule) == [f"V{i:02d}" for i in range(1, 17)]
    assert (by_rule["V01"].findings, by_rule["V01"].objects, by_rule["V01"].quarantined) == (
        2,
        2,
        1,
    )
    assert by_rule["V12"].findings == 1 and by_rule["V12"].quarantined == 0
    assert by_rule["V05"].findings == 0


def test_html_has_rule_summary_and_object_list_and_escapes():
    html = render_html(_fake_data())
    assert "Summary per rule" in html and "Findings (3)" in html
    assert "Quarantined objects (1)" in html
    assert "&lt;n&amp;1&gt;" in html and "<n&1>" not in html  # IDs are data, not markup


def test_gpkg_layers_without_database(tmp_path):
    path = tmp_path / "issues.gpkg"
    write_gpkg(_fake_data(), path)
    layers = dict(pyogrio.list_layers(path))
    assert layers == {name: geom for name, (_, _, geom) in GPKG_LAYERS.items()}
    assert pyogrio.read_info(path, layer="edge_issues")["features"] == 2
    assert pyogrio.read_info(path, layer="node_issues")["features"] == 1  # null geometry kept
    assert pyogrio.read_info(path, layer="quarantine_nodes")["features"] == 0
    assert pyogrio.read_info(path, layer="edge_issues")["crs"] == "EPSG:2180"


# --- with PostGIS (skipped when it is not reachable) ------------------------------------


def _rows(settings, sql, params=()):
    with psycopg.connect(settings.pg_conninfo) as conn:
        return conn.execute(sql, params).fetchall()


def _ids(settings, sql) -> set:
    return {r[0] for r in _rows(settings, sql)}


def test_clean_run_passes_the_gate_unchanged(warehouse, runs):
    clean, _ = runs
    result = transform(warehouse, clean)
    gate = result.gate
    assert gate.run_id == clean and gate.network == "Net3"
    assert gate.quarantined == {"node": 0, "edge": 0} and gate.cascaded == 0
    assert gate.marts == gate.staging == {"node": 97, "edge": 119}
    assert gate.warned == {"node": 0, "edge": 0}
    assert _rows(warehouse, "SELECT count(*) FROM validation.issues") == [(0,)]
    labels = _rows(warehouse, "SELECT label, count(*) FROM marts.graph_nodes GROUP BY 1")
    assert dict(labels) == {"Junction": 92, "Tank": 3, "Reservoir": 2}


@pytest.fixture(scope="module")
def dirty_result(warehouse, runs):
    return transform(warehouse, runs[1])


def test_objects_with_an_error_are_not_in_marts(warehouse, dirty_result):
    """Session 10 acceptance: no object with an ERROR finding reaches marts."""
    err_nodes = _ids(
        warehouse,
        "SELECT object_id FROM validation.issues WHERE severity = 'ERROR' AND object_type = 'node'",
    )
    err_edges = _ids(
        warehouse,
        "SELECT object_id FROM validation.issues WHERE severity = 'ERROR' AND object_type = 'edge'",
    )
    assert err_nodes and err_edges  # the check is not vacuous
    marts_nodes = _ids(warehouse, "SELECT node_id FROM marts.graph_nodes")
    marts_edges = _ids(warehouse, "SELECT edge_id FROM marts.graph_edges")
    assert not err_nodes & marts_nodes
    assert not err_edges & marts_edges
    # Every edge in marts connects two nodes in marts (the cascade).
    ends = _rows(warehouse, "SELECT from_node, to_node FROM marts.graph_edges")
    assert {n for pair in ends for n in pair} <= marts_nodes
    # Nothing is lost on the way: staging = marts + quarantine, per object ID.
    staging_nodes = _ids(warehouse, "SELECT node_id FROM staging.stg_nodes")
    staging_edges = _ids(warehouse, "SELECT edge_id FROM staging.stg_edges")
    held_nodes = _ids(
        warehouse, "SELECT object_id FROM validation.quarantine WHERE object_type = 'node'"
    )
    held_edges = _ids(
        warehouse, "SELECT object_id FROM validation.quarantine WHERE object_type = 'edge'"
    )
    assert marts_nodes | held_nodes == staging_nodes - {None}
    assert marts_edges | held_edges == staging_edges - {None}
    assert held_nodes == err_nodes  # nodes are held only for their own errors
    assert err_edges <= held_edges


def test_issues_hold_every_finding(warehouse, dirty_result):
    counts = dict(_rows(warehouse, "SELECT rule_id, count(*) FROM validation.issues GROUP BY 1"))
    assert {r: n for r, n in dirty_result.violations().items() if n} == counts
    # Row tests name the object and the CSV line; duplicated IDs keep both lines.
    v01 = _rows(
        warehouse,
        "SELECT object_id, line_no, details->>'column' FROM validation.issues"
        " WHERE rule_id = 'V01'",
    )
    assert all(line is not None and col == "edge_id" for _, line, col in v01)
    assert len({line for _, line, _ in v01}) == len(v01)
    srids = _ids(warehouse, "SELECT DISTINCT st_srid(geom) FROM validation.issues")
    assert srids <= {2180, None}


def test_cascade_and_warnings(warehouse, dirty_result):
    cascade = _rows(
        warehouse,
        "SELECT object_id, related_nodes FROM validation.quarantine"
        " WHERE reason = 'endpoint_quarantined'",
    )
    held = _ids(warehouse, "SELECT object_id FROM validation.quarantine WHERE object_type = 'node'")
    assert cascade and dirty_result.gate.cascaded == len(cascade)
    for edge, related in cascade:
        assert related and set(related) <= held, edge
    # Objects with only warnings are loaded and flagged with their rules.
    warned = dict(
        _rows(
            warehouse,
            "SELECT edge_id, warning_rules FROM marts.graph_edges WHERE has_warning",
        )
    )
    expected = {}
    for oid, rule in _rows(
        warehouse,
        "SELECT object_id, rule_id FROM validation.issues"
        " WHERE severity = 'WARNING' AND object_type = 'edge'",
    ):
        expected.setdefault(oid, set()).add(rule)
    in_marts = _ids(warehouse, "SELECT edge_id FROM marts.graph_edges")
    assert warned and {e: set(r) for e, r in warned.items()} == {
        e: r for e, r in expected.items() if e in in_marts
    }


def test_report_files(warehouse, dirty_result, tmp_path):
    result = write_report(warehouse, tmp_path)
    data = result.data
    assert result.out_dir == tmp_path / "Net3" / f"run_{dirty_result.run_id}"
    html = result.files["html"].read_text()
    for rule in data.rules:
        assert f"<td>{rule.rule_id}</td>" in html
    assert f"Findings ({data.total_findings})" in html
    with result.files["csv"].open() as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == data.total_findings == sum(dirty_result.violations().values())
    assert all(json.loads(r["details"]) is not None for r in rows)
    gpkg = result.files["gpkg"]
    layers = dict(pyogrio.list_layers(gpkg))
    assert set(layers) == set(GPKG_LAYERS)
    by_type = {"node": 0, "edge": 0}
    for issue in data.issues:
        by_type[issue["object_type"]] += 1
    assert pyogrio.read_info(gpkg, layer="node_issues")["features"] == by_type["node"]
    assert pyogrio.read_info(gpkg, layer="edge_issues")["features"] == by_type["edge"]
    assert (
        pyogrio.read_info(gpkg, layer="quarantine_edges")["features"]
        == data.gate.quarantined["edge"]
    )
    for layer in layers:
        assert pyogrio.read_info(gpkg, layer=layer)["crs"] == "EPSG:2180"


def test_report_refuses_another_run(warehouse, runs, dirty_result, tmp_path):
    with pytest.raises(ReportError, match="transform --run-id"):
        write_report(warehouse, tmp_path, run_id=runs[0])


def test_cli_report(warehouse, dirty_result, runs, monkeypatch, tmp_path):
    monkeypatch.setenv("PG_DB", warehouse.pg_db)
    ok = runner.invoke(cli.app, ["report", "--out-dir", str(tmp_path)])
    assert ok.exit_code == 0, ok.output
    assert "report.html" in ok.output
    wrong = runner.invoke(cli.app, ["report", "--run-id", str(runs[0])])
    assert wrong.exit_code == 1
