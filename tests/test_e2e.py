"""Session 13: `hdised run-all` end to end on clean and corrupted Net3.

Needs PostGIS and Neo4j with APOC and GDS; skipped without them. Uses a throwaway
PostGIS database and resets the Neo4j graph (see conftest.py).
"""

import pytest
from typer.testing import CliRunner

from etl import cli

runner = CliRunner()


@pytest.mark.e2e
def test_run_all_clean_and_injected(graph, monkeypatch, tmp_path):
    settings, driver = graph
    from neo4j.exceptions import ClientError

    try:
        driver.execute_query("RETURN gds.version() AS g, apoc.version() AS a")
    except ClientError:
        pytest.skip("Neo4j has no APOC or GDS plugin")
    monkeypatch.setenv("PG_DB", settings.pg_db)
    dirs = ["--data-dir", str(tmp_path / "data"), "--reports-dir", str(tmp_path / "reports")]

    clean = runner.invoke(cli.app, ["run-all", "--network", "Net3", *dirs])
    assert clean.exit_code == 0, clean.output
    for step in ("extract", "load-raw", "transform", "report", "load-graph", "queries"):
        assert f"  {step}" in clean.output
    assert "false-positive test passed" in clean.output
    assert "False-positive test passed" in (tmp_path / "reports/evaluation.md").read_text()

    dirty = runner.invoke(
        cli.app, ["run-all", "--network", "Net3", "--inject", "--seed", "42", *dirs]
    )
    assert dirty.exit_code == 0, dirty.output
    assert "  inject" in dirty.output
    evaluation = (tmp_path / "reports/evaluation.md").read_text()
    assert "injected, seed 42" in evaluation
    rows = {
        line.split("|")[1].strip(): [c.strip() for c in line.split("|")[2:-1]]
        for line in evaluation.splitlines()
        if line.startswith("| V") or line.startswith("| all")
    }
    # every injected error type is detected by its rule
    for rule in ("V01", "V02", "V05", "V07", "V08", "V09", "V11", "V13", "V14", "V15"):
        assert rows[rule][8] == "1.00", (rule, rows[rule])  # recall
    assert rows["all"][5] == "0"  # no false positive on the injected run
    assert (tmp_path / "reports/queries.md").is_file()
    assert (tmp_path / "reports/Net3").is_dir()
