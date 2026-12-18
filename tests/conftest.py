import uuid

import psycopg
import pytest

from etl.config import Settings, get_settings
from etl.extract import GeorefOptions, extract
from etl.inject import inject
from etl.load_raw import load_raw, resolve_source

ENV_VARS = (
    "PG_HOST",
    "PG_PORT",
    "PG_USER",
    "PG_PASSWORD",
    "PG_DB",
    "NEO4J_URI",
    "NEO4J_USER",
    "NEO4J_PASSWORD",
    "OLLAMA_URL",
    "OLLAMA_MODEL",
    "TARGET_SRID",
    "SNAP_TOLERANCE_M",
)


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """Run every test without the developer's .env and environment variables."""
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


# --- PostGIS fixtures shared by the warehouse tests (skipped without PostGIS) ---------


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


# --- Neo4j fixture shared by the graph tests (skipped without Neo4j) -----------------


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
