import csv
import os
import re
import shutil
import uuid

import psycopg
import pytest
import yaml
from shapely import wkt as shapely_wkt
from typer.testing import CliRunner

from etl import cli
from etl.config import Settings
from etl.extract import GeorefOptions, extract
from etl.inject import inject
from etl.load_raw import load_raw, resolve_source
from etl.transform import DBT_DIR, _pg_env, dbt_args, transform

runner = CliRunner()
RULES_V01_V05 = ("V01", "V02", "V03", "V04", "V05")
RULES_V06_V10 = ("V06", "V07", "V08", "V09", "V10")
RULES = RULES_V01_V05 + RULES_V06_V10
# Known overlaps (docs/progress.md, Session 13 evaluation): a self-loop keeps its drawn
# geometry, so its end point is away from its (new) to_node and V07 fires as well.
OVERLAPS = {"V07": {"V11"}}
CONFIG_RE = re.compile(r"\{\{\s*config\((.*?)\)\s*\}\}", re.S)


def _schema_tests():
    doc = yaml.safe_load((DBT_DIR / "models" / "staging" / "schema.yml").read_text())
    for model in doc["models"]:
        for column in model["columns"]:
            for test in column.get("data_tests", []):
                ((kind, body),) = test.items()
                yield model["name"], column["name"], kind, body


# --- without a database -----------------------------------------------------------------


def _singular_tests():
    """(name, rule_id, severity, dbt severity) of every SQL test in dbt/tests/."""
    for path in sorted((DBT_DIR / "tests").glob("*.sql")):
        config = CONFIG_RE.search(path.read_text()).group(1)
        rule = re.search(r"'rule_id':\s*'(V\d\d)'", config).group(1)
        severity = re.search(r"'severity':\s*'(ERROR|WARNING)'", config).group(1)
        dbt_severity = re.search(r"^severity='(\w+)'", config).group(1)
        yield path.stem, rule, severity, dbt_severity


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
    singular = list(_singular_tests())
    for name, rule, severity, dbt_severity in singular:
        assert rule in catalog and name.startswith(rule.lower() + "_"), name
        assert severity in catalog[rule].split("/"), name
        assert dbt_severity == {"ERROR": "error", "WARNING": "warn"}[severity], name
        names.append(name)
    assert len(names) == len(set(names))  # store_failures tables must not collide
    assert {n[:3] for n in names} == {r.lower() for r in RULES}


def test_every_singular_test_is_described():
    doc = yaml.safe_load((DBT_DIR / "tests" / "schema.yml").read_text())
    described = {t["name"]: t["description"] for t in doc["data_tests"]}
    names = {name for name, *_ in _singular_tests()}
    assert set(described) == names
    for name, text in described.items():
        assert name[:3].upper() in text, name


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
    assert result.violations() == dict.fromkeys(RULES, 0)
    assert all(c.status == "pass" for c in result.checks)


def _found(settings, result) -> dict[str, set[str]]:
    """Object IDs reported per rule (singular tests: object_id; schema tests: the row's ID)."""
    found: dict[str, set[str]] = {rule: set() for rule in RULES}
    with psycopg.connect(settings.pg_conninfo) as conn:
        for check in result.checks:
            if not check.failures:
                continue
            columns = {
                r[0]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_schema = 'validation' AND table_name = %s",
                    (check.name,),
                )
            }
            key = next(c for c in ("object_id", "edge_id", "node_id") if c in columns)
            rows = conn.execute(f"SELECT {key} FROM validation.{check.name}").fetchall()
            found[check.rule_id] |= {r[0] for r in rows}
    return found


def test_injected_errors_are_detected(warehouse, runs, data_dirs):
    _, dirty = runs
    _, injected = data_dirs
    result = transform(warehouse, dirty)
    with (injected / "Net3" / "42" / "ground_truth.csv").open() as fh:
        truth = list(csv.DictReader(fh))
    found = _found(warehouse, result)

    # Every injected error of V01-V10 is found under its rule...
    for row in truth:
        if row["expected_rule"] in RULES:
            assert row["object_id"] in found[row["expected_rule"]], row
    # ...and nothing else is reported, apart from the documented overlaps.
    expected = {
        rule: {
            r["object_id"]
            for r in truth
            if r["expected_rule"] == rule or r["expected_rule"] in OVERLAPS.get(rule, ())
        }
        for rule in RULES
    }
    assert found == expected
    for rule in ("V07", "V08", "V09"):
        assert any(r["expected_rule"] == rule for r in truth), rule  # the check is not vacuous


@pytest.fixture(scope="module")
def handmade_run(warehouse, data_dirs, tmp_path_factory):
    """Clean Net3 plus geometry errors the injector does not make (V06, V10)."""
    raw, _ = data_dirs
    src = tmp_path_factory.mktemp("handmade")
    shutil.copy(raw / "Net3" / "nodes.csv", src / "nodes.csv")
    shutil.copy(raw / "Net3" / "edges.csv", src / "edges.csv")
    with (src / "nodes.csv").open("a", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["bad_wkt", "JUNCTION", "10", "0", "POINT (358900 506500"])
        w.writerow(["wrong_srid", "JUNCTION", "10", "0", "SRID=4326;POINT (16.93 52.41)"])
        w.writerow(["wrong_type", "JUNCTION", "10", "0", "LINESTRING (0 0, 1 1)"])
        w.writerow(["empty", "JUNCTION", "10", "0", "POINT EMPTY"])
    with (src / "edges.csv").open() as fh:
        pipe = next(r for r in csv.DictReader(fh) if r["edge_id"] == "101")
    start, end = re.findall(r"[\d.]+ [\d.]+", pipe["geom_wkt"])
    (sx, sy), (ex, ey) = (map(float, p.split()) for p in (start, end))
    mid = f"{(sx + ex) / 2 + 50:.3f} {(sy + ey) / 2 + 50:.3f}"
    detour = f"LINESTRING ({start}, {mid}, {end})"
    with (src / "edges.csv").open("a", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        # Same pipe entered again under a new ID, in the opposite direction: V10.
        reverse = f"LINESTRING ({end}, {start})"
        w.writerow(
            [
                *{
                    **pipe,
                    "edge_id": "101_copy",
                    "from_node": pipe["to_node"],
                    "to_node": pipe["from_node"],
                    "geom_wkt": reverse,
                }.values()
            ]
        )
        # The same pipe in another CRS: V06 only; no spatial rule may mix it with EPSG:2180.
        w.writerow(
            [
                *{
                    **pipe,
                    "edge_id": "101_wgs84",
                    "geom_wkt": "SRID=4326;LINESTRING (16.9 52.4, 16.91 52.41)",
                }.values()
            ]
        )
        # A second pipe between the same nodes on another route: not a duplicate.
        length = f"{shapely_wkt.loads(detour).length:.6f}"
        w.writerow(
            [*{**pipe, "edge_id": "101_detour", "length_m": length, "geom_wkt": detour}.values()]
        )
    with psycopg.connect(warehouse.pg_conninfo, autocommit=True) as conn:
        return load_raw(conn, resolve_source("Net3", None, src)).run_id


def test_handmade_geometry_errors_are_detected(warehouse, handmade_run):
    result = transform(warehouse, handmade_run)
    found = _found(warehouse, result)
    assert found["V06"] == {"bad_wkt", "wrong_srid", "wrong_type", "empty", "101_wgs84"}
    assert found["V10"] == {"101_copy"}
    assert all(not found[r] for r in RULES if r not in ("V06", "V10")), found
    with psycopg.connect(warehouse.pg_conninfo) as conn:
        problems = dict(
            conn.execute(
                "SELECT object_id, details->'problems'->>0 FROM validation.v06_invalid_geometry"
            ).fetchall()
        )
    assert problems == {
        "bad_wkt": "unparsable",
        "wrong_srid": "wrong_srid",
        "wrong_type": "wrong_type",
        "empty": "empty",
        "101_wgs84": "wrong_srid",
    }


def test_default_run_is_the_latest(warehouse, runs):
    with psycopg.connect(warehouse.pg_conninfo) as conn:
        (last,) = conn.execute("SELECT max(run_id) FROM raw.runs").fetchone()
    assert last != runs[0]
    latest = transform(warehouse)  # no run_id: the run loaded last
    assert latest.violations() == transform(warehouse, last).violations()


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
