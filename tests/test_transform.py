import csv
import os
import uuid

import psycopg
import pytest
import yaml
from typer.testing import CliRunner

from etl import cli
from etl.config import Settings
from etl.extract import GeorefOptions, extract
from etl.inject import inject
from etl.load_raw import load_raw, resolve_source
from etl.transform import DBT_DIR, _pg_env, dbt_args, transform

runner = CliRunner()
RULES_V01_V05 = ("V01", "V02", "V03", "V04", "V05")


def _schema_tests():
    doc = yaml.safe_load((DBT_DIR / "models" / "staging" / "schema.yml").read_text())
    for model in doc["models"]:
        for column in model["columns"]:
            for test in column.get("data_tests", []):
                ((kind, body),) = test.items()
                yield model["name"], column["name"], kind, body


# --- without a database -----------------------------------------------------------------


def test_rule_catalog_seed_lists_v01_to_v16():
    with (DBT_DIR / "seeds" / "validation_rules.csv").open() as fh:
        rows = list(csv.DictReader(fh))
    assert [r["rule_id"] for r in rows] == [f"V{i:02d}" for i in range(1, 17)]
    assert {r["severity"] for r in rows} <= {"ERROR", "WARNING", "WARNING/ERROR"}


def test_every_test_is_named_after_its_catalogued_rule():
    with (DBT_DIR / "seeds" / "validation_rules.csv").open() as fh:
        catalog = {r["rule_id"]: r["severity"] for r in csv.DictReader(fh)}
    names = []
    for _, _, _, body in _schema_tests():
        rule = body["config"]["meta"]["rule_id"]
        assert rule in catalog and body["name"].startswith(rule.lower() + "_"), body["name"]
        assert body["config"]["meta"]["severity"] == catalog[rule]
        names.append(body["name"])
    assert len(names) == len(set(names))  # store_failures tables must not collide
    assert {n[:3] for n in names} == {r.lower() for r in RULES_V01_V05}


def test_dbt_args_and_env_are_scoped(monkeypatch):
    assert dbt_args("build", None)[:1] == ["build"]
    assert dbt_args("build", 7)[-2:] == ["--vars", '{"run_id": 7}']
    monkeypatch.setenv("PG_DB", "outer")
    with _pg_env(Settings(_env_file=None, pg_db="inner")):
        assert os.environ["PG_DB"] == "inner"
    assert os.environ["PG_DB"] == "outer"


# --- with PostGIS (skipped when it is not reachable) ------------------------------------


@pytest.fixture(scope="module")
def data_dirs(tmp_path_factory):
    root = tmp_path_factory.mktemp("data")
    raw, injected = root / "raw", root / "injected"
    extract("Net3", raw, GeorefOptions(358900.0, 506500.0), root / "out")
    inject("Net3", 42, 0.05, None, raw, injected, valves=0.2)
    return raw, injected


@pytest.fixture(scope="module")
def warehouse():
    """A throwaway PostGIS database with the warehouse schemas."""
    base = Settings(_env_file=None)
    try:
        admin = psycopg.connect(base.pg_conninfo, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("PostGIS is not reachable (start it with `docker compose up -d`)")
    name = f"hdised_test_{uuid.uuid4().hex[:8]}"
    with admin:
        admin.execute(f"CREATE DATABASE {name}")
    settings = base.model_copy(update={"pg_db": name})
    with psycopg.connect(settings.pg_conninfo, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION postgis")
    yield settings
    with psycopg.connect(base.pg_conninfo, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture(scope="module")
def runs(warehouse, data_dirs):
    raw, injected = data_dirs
    with psycopg.connect(warehouse.pg_conninfo, autocommit=True) as conn:
        clean = load_raw(conn, resolve_source("Net3", None, None, raw, injected)).run_id
        dirty = load_raw(conn, resolve_source("Net3", 42, None, raw, injected)).run_id
    return clean, dirty


def test_clean_net3_has_no_violations(warehouse, runs):
    clean, _ = runs
    result = transform(warehouse, clean)
    assert len(result.checks) > 0
    assert result.violations() == dict.fromkeys(RULES_V01_V05, 0)
    assert all(c.status == "pass" for c in result.checks)


def test_injected_errors_are_detected(warehouse, runs, data_dirs):
    _, dirty = runs
    _, injected = data_dirs
    result = transform(warehouse, dirty)
    with (injected / "Net3" / "42" / "ground_truth.csv").open() as fh:
        truth = [r for r in csv.DictReader(fh) if r["expected_rule"] in RULES_V01_V05]
    assert {r["expected_rule"] for r in truth} <= set(RULES_V01_V05)

    found: dict[str, set[str]] = {rule: set() for rule in RULES_V01_V05}
    with psycopg.connect(warehouse.pg_conninfo) as conn:
        for check in result.checks:
            if check.failures:
                rows = conn.execute(f"SELECT edge_id FROM validation.{check.name}").fetchall()
                found[check.rule_id] |= {r[0] for r in rows}
    for row in truth:
        assert row["object_id"] in found[row["expected_rule"]], row
    # ...and nothing outside the ground truth is reported by V01-V05.
    expected = {
        rule: {r["object_id"] for r in truth if r["expected_rule"] == rule} for rule in found
    }
    assert found == expected


def test_default_run_is_the_latest(warehouse, runs):
    _, dirty = runs
    latest = transform(warehouse)  # no run_id: the injected run was loaded last
    assert latest.violations() == transform(warehouse, dirty).violations()


def test_cli_transform(warehouse, runs, monkeypatch):
    clean, _ = runs
    monkeypatch.setenv("PG_DB", warehouse.pg_db)
    result = runner.invoke(cli.app, ["transform", "--run-id", str(clean)])
    assert result.exit_code == 0, result.output
    assert "Total violations: 0" in result.output


def test_cli_transform_reports_dbt_errors(warehouse, monkeypatch):
    monkeypatch.setenv("PG_DB", warehouse.pg_db)
    monkeypatch.setattr(
        "etl.transform.dbt_args", lambda *a, **k: ["build", "--project-dir", "/nonexistent"]
    )
    result = runner.invoke(cli.app, ["transform"])
    assert result.exit_code == 1
