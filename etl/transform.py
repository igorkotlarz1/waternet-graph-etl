"""Run dbt (staging, validation rules, quality gate, marts) on one raw run (Sessions 7-10).

dbt reports a failing rule as an error; for the pipeline that is a result, not a crash.
`transform` therefore separates rule failures (reported per rule, offending rows stored in
`validation.<test name>`) from real errors (a model or test that could not run), which
raise `TransformError`.

It runs `dbt seed`, `dbt run` and `dbt test` instead of `dbt build`: `build` skips every
model downstream of a failing test, so an ERROR rule on staging (e.g. V01 duplicates) would
skip `int_components` and with it the topology rules V12, V13 and V15.

The quality gate (Session 10: `validation.issues`, `validation.quarantine`, `marts.*`,
all tagged `gate`) reads the tables that `dbt test` stores, so it is built in a second
pass after the rule tests, followed by its own tests. Those gate tests assert that the
gate worked (unique IDs, edges point at loaded nodes); a failing gate test is a bug, so it
raises `TransformError` like a model that cannot run.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from etl.config import Settings

DBT_DIR = Path(__file__).resolve().parent.parent / "dbt"
GATE = "tag:gate"
# (command, extra selection arguments)
DBT_STEPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("seed", ()),
    ("run", ("--exclude", GATE)),
    ("test", ("--exclude", GATE)),
    ("run", ("--select", GATE)),
    ("test", ("--select", GATE)),
)


class TransformError(RuntimeError):
    """dbt could not run a model, seed or test."""


@dataclass(frozen=True)
class RuleCheck:
    """Outcome of one dbt test (one check of a validation rule)."""

    name: str
    rule_id: str
    severity: str
    status: str  # pass | fail | warn
    failures: int


@dataclass(frozen=True)
class GateSummary:
    """Object counts of the selected run before and after the quality gate."""

    run_id: int
    network: str
    staging: dict[str, int]  # node / edge -> rows in staging
    quarantined: dict[str, int]  # node / edge -> objects held back
    cascaded: int  # edges held back only because an end node is quarantined
    marts: dict[str, int]  # node / edge -> rows in marts
    warned: dict[str, int]  # node / edge -> rows in marts with has_warning


@dataclass(frozen=True)
class TransformResult:
    run_id: int | None
    checks: list[RuleCheck]
    gate: GateSummary | None = None

    def violations(self) -> dict[str, int]:
        """Offending rows per rule ID, including rules with 0."""
        out: dict[str, int] = {}
        for check in self.checks:
            out[check.rule_id] = out.get(check.rule_id, 0) + check.failures
        return dict(sorted(out.items()))


@contextmanager
def _pg_env(settings: Settings):
    """Expose the connection settings (which may come from .env) to dbt's env_var()."""
    values = {
        "PG_HOST": settings.pg_host,
        "PG_PORT": str(settings.pg_port),
        "PG_USER": settings.pg_user,
        "PG_PASSWORD": settings.pg_password.get_secret_value(),
        "PG_DB": settings.pg_db,
    }
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


def dbt_args(command: str, run_id: int | None, dbt_dir: Path = DBT_DIR) -> list[str]:
    args = [command, "--project-dir", str(dbt_dir), "--profiles-dir", str(dbt_dir)]
    if run_id is not None:
        args += ["--vars", json.dumps({"run_id": run_id})]
    return args


def transform(settings: Settings, run_id: int | None = None) -> TransformResult:
    """dbt seed, run and test for `run_id` (default: the latest raw run); return the checks."""
    from dbt.cli.main import dbtRunner

    results = []
    with _pg_env(settings):
        for command, selection in DBT_STEPS:
            args = [*dbt_args(command, run_id), *selection, "--log-level", "none"]
            res = dbtRunner().invoke(args)
            if res.exception is not None:
                raise TransformError(f"dbt {command} failed to start: {res.exception}")
            results.extend(res.result or [])

    checks: list[RuleCheck] = []
    errors: list[str] = []
    for r in results:
        node = r.node
        status = str(r.status).lower().split(".")[-1]
        if node.resource_type != "test":
            if status not in ("success", "pass"):
                errors.append(f"{node.name}: {status} {r.message or ''}".strip())
            continue
        if status == "error":
            errors.append(f"{node.name}: {r.message}")
            continue
        meta = node.config.meta or {}
        if not meta.get("rule_id"):
            # A gate test: any failure means the gate let a bad object through.
            if status != "pass":
                errors.append(f"{node.name}: gate check {status} ({r.failures} rows)")
            continue
        checks.append(
            RuleCheck(
                name=node.name,
                rule_id=meta.get("rule_id", "?"),
                severity=meta.get("severity", "ERROR"),
                status=status,
                failures=int(r.failures or 0),
            )
        )
    if errors:
        raise TransformError("dbt errors:\n  " + "\n  ".join(errors))
    gate = gate_summary(settings)
    return TransformResult(run_id, sorted(checks, key=lambda c: c.name), gate)


GATE_SQL = """
select
    coalesce((select min(run_id) from staging.stg_nodes),
             (select min(run_id) from staging.stg_edges)),
    (select count(*) from staging.stg_nodes),
    (select count(*) from staging.stg_edges),
    (select count(*) from validation.quarantine where object_type = 'node'),
    (select count(*) from validation.quarantine where object_type = 'edge'),
    (select count(*) from validation.quarantine where reason = 'endpoint_quarantined'),
    (select count(*) from marts.graph_nodes),
    (select count(*) from marts.graph_edges),
    (select count(*) from marts.graph_nodes where has_warning),
    (select count(*) from marts.graph_edges where has_warning)
"""


def gate_summary(settings: Settings) -> GateSummary:
    """Counts of the run that the last `transform` built (staging, quarantine, marts)."""
    import psycopg

    with psycopg.connect(settings.pg_conninfo) as conn:
        row = conn.execute(GATE_SQL).fetchone()
        run_id = row[0]
        network = conn.execute(
            "select network from raw.runs where run_id = %s", (run_id,)
        ).fetchone()
    return GateSummary(
        run_id=int(run_id) if run_id is not None else 0,
        network=network[0] if network else "?",
        staging={"node": row[1], "edge": row[2]},
        quarantined={"node": row[3], "edge": row[4]},
        cascaded=row[5],
        marts={"node": row[6], "edge": row[7]},
        warned={"node": row[8], "edge": row[9]},
    )
