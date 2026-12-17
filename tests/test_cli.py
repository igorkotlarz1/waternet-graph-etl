import re

import pytest
from typer.testing import CliRunner

from etl import cli
from etl.doctor import CheckResult

runner = CliRunner()

# Commands from docs/context.md section 3 and docs/architecture.html.
EXPECTED_COMMANDS = (
    "doctor",
    "extract",
    "inject",
    "load-raw",
    "transform",
    "report",
    "load-graph",
    "queries",
    "evaluate",
    "run-all",
    "ask",
)


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_help_lists_all_commands():
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    out = _plain(result.output)
    for command in EXPECTED_COMMANDS:
        assert re.search(rf"\b{re.escape(command)}\b", out), command


def test_version():
    result = runner.invoke(cli.app, ["--version"])
    assert result.exit_code == 0
    assert "hdised" in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["extract"],
        ["inject", "--seed", "1"],
        ["load-raw"],
        ["transform"],
        ["report"],
        ["load-graph"],
        ["queries"],
        ["evaluate"],
        ["run-all"],
        ["ask", "how many tanks?"],
    ],
)
def test_stub_commands_exit_with_not_implemented(args):
    result = runner.invoke(cli.app, args)
    assert result.exit_code == cli.NOT_IMPLEMENTED_EXIT_CODE
    assert "not implemented yet" in _plain(result.output)


def test_doctor_all_ok(monkeypatch):
    monkeypatch.setattr(cli, "run_checks", lambda _s: [CheckResult("PostgreSQL", True, "16.4")])
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 0
    assert "All checks passed" in result.output


def test_doctor_failure_exits_non_zero(monkeypatch):
    monkeypatch.setattr(
        cli,
        "run_checks",
        lambda _s: [CheckResult("PostgreSQL", True, "16.4"), CheckResult("GDS", False, "nope")],
    )
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 1
    assert "1 check(s) failed" in _plain(result.output)
