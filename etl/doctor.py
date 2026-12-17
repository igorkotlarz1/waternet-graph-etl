"""Connectivity checks for `hdised doctor`."""

from collections.abc import Callable
from dataclasses import dataclass

from etl.config import WAREHOUSE_SCHEMAS, Settings

CONNECT_TIMEOUT_S = 5


@dataclass(frozen=True)
class CheckResult:
    """Outcome of a single check."""

    name: str
    ok: bool
    detail: str


def check_postgis(settings: Settings) -> list[CheckResult]:
    """Check PostgreSQL, the PostGIS extension and the warehouse schemas."""
    import psycopg

    try:
        conn = psycopg.connect(settings.pg_conninfo, connect_timeout=CONNECT_TIMEOUT_S)
    except psycopg.Error as exc:
        return [CheckResult("PostgreSQL", False, _first_line(exc))]

    results: list[CheckResult] = []
    with conn:
        pg_version = conn.execute("SHOW server_version").fetchone()[0]
        results.append(CheckResult("PostgreSQL", True, pg_version))

        try:
            postgis_version = conn.execute("SELECT postgis_lib_version()").fetchone()[0]
            results.append(CheckResult("PostGIS", True, postgis_version))
        except psycopg.Error as exc:
            conn.rollback()
            results.append(CheckResult("PostGIS", False, _first_line(exc)))

        rows = conn.execute(
            "SELECT schema_name FROM information_schema.schemata WHERE schema_name = ANY(%s)",
            (list(WAREHOUSE_SCHEMAS),),
        ).fetchall()
        present = {row[0] for row in rows}
        missing = [s for s in WAREHOUSE_SCHEMAS if s not in present]
        detail = "/".join(WAREHOUSE_SCHEMAS) if not missing else f"missing: {', '.join(missing)}"
        results.append(CheckResult("Schemas", not missing, detail))
    return results


def check_neo4j(settings: Settings) -> list[CheckResult]:
    """Check Neo4j and the APOC and GDS plugins."""
    from neo4j import GraphDatabase
    from neo4j.exceptions import Neo4jError, ServiceUnavailable

    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    results: list[CheckResult] = []
    try:
        with GraphDatabase.driver(
            settings.neo4j_uri, auth=auth, connection_timeout=CONNECT_TIMEOUT_S
        ) as driver:
            driver.verify_connectivity()
            record = driver.execute_query(
                "CALL dbms.components() YIELD name, versions, edition "
                "RETURN name, versions[0] AS version, edition"
            ).records[0]
            results.append(CheckResult("Neo4j", True, f"{record['version']} {record['edition']}"))
            for plugin, query in (
                ("APOC", "RETURN apoc.version() AS v"),
                ("GDS", "RETURN gds.version() AS v"),
            ):
                try:
                    version = driver.execute_query(query).records[0]["v"]
                    results.append(CheckResult(plugin, True, version))
                except Neo4jError as exc:
                    results.append(CheckResult(plugin, False, _first_line(exc)))
    except (ServiceUnavailable, Neo4jError, OSError, ValueError) as exc:
        results.append(CheckResult("Neo4j", False, _first_line(exc)))
    return results


Check = Callable[[Settings], list[CheckResult]]
DEFAULT_CHECKS: tuple[Check, ...] = (check_postgis, check_neo4j)


def run_checks(settings: Settings, checks: tuple[Check, ...] = DEFAULT_CHECKS) -> list[CheckResult]:
    """Run all checks; an unexpected exception in one check does not stop the others."""
    results: list[CheckResult] = []
    for check in checks:
        try:
            results.extend(check(settings))
        except Exception as exc:  # report, never crash the doctor
            results.append(CheckResult(check.__name__, False, _first_line(exc)))
    return results


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text.splitlines()[0]
