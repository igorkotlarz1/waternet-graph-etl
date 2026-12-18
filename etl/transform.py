"""Run dbt (staging models and validation rules) on one raw run (Sessions 7-9).

dbt reports a failing rule as an error; for the pipeline that is a result, not a crash.
`transform` therefore separates rule failures (reported per rule, offending rows stored in
`validation.<test name>`) from real errors (a model or test that could not run), which
raise `TransformError`.

It runs `dbt seed`, `dbt run` and `dbt test` instead of `dbt build`: `build` skips every
model downstream of a failing test, so an ERROR rule on staging (e.g. V01 duplicates) would
skip `int_components` and with it the topology rules V12, V13 and V15.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from etl.config import Settings

DBT_DIR = Path(__file__).resolve().parent.parent / "dbt"
DBT_STEPS = ("seed", "run", "test")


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
class TransformResult:
    run_id: int | None
    checks: list[RuleCheck]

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
        for command in DBT_STEPS:
            res = dbtRunner().invoke([*dbt_args(command, run_id), "--log-level", "none"])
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
    return TransformResult(run_id, sorted(checks, key=lambda c: c.name))
