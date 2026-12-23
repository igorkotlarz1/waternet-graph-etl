"""`hdised` command-line interface (Typer). One command per pipeline stage."""

import time
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from etl import __version__
from etl.config import get_settings
from etl.doctor import run_checks

app = typer.Typer(
    name="hdised",
    help="HDiSED: EPANET water network -> PostGIS + dbt validation -> Neo4j graph.",
    no_args_is_help=True,
    add_completion=False,
)

NOT_IMPLEMENTED_EXIT_CODE = 2

NetworkOpt = Annotated[
    str,
    typer.Option("--network", "-n", help="WNTR example network name or path to an .inp file."),
]
SeedOpt = Annotated[int, typer.Option("--seed", help="Random seed of the injected dataset.")]


def _not_implemented(command: str, session: int) -> NoReturn:
    typer.secho(
        f"'{command}' is not implemented yet (planned for Session {session}, see docs/goals.md).",
        fg=typer.colors.YELLOW,
        err=True,
    )
    raise typer.Exit(code=NOT_IMPLEMENTED_EXIT_CODE)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"hdised {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_version_callback, is_eager=True, help="Show version and exit."
        ),
    ] = False,
) -> None:
    """HDiSED water network ETL pipeline."""


@app.command()
def doctor() -> None:
    """Check connectivity to PostGIS (version, schemas) and Neo4j (APOC, GDS)."""
    results = run_checks(get_settings())
    width = max(len(r.name) for r in results)
    for r in results:
        status = (
            typer.style("OK  ", fg=typer.colors.GREEN)
            if r.ok
            else typer.style("FAIL", fg=typer.colors.RED)
        )
        typer.echo(f"[{status}] {r.name.ljust(width)}  {r.detail}")
    failed = sum(not r.ok for r in results)
    if failed:
        typer.secho(f"{failed} check(s) failed.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    typer.secho("All checks passed.", fg=typer.colors.GREEN)


@app.command()
def extract(
    network: NetworkOpt = "Net3",
    out_dir: Annotated[
        Path, typer.Option("--out-dir", help="CSV output root; files go to <out-dir>/<network>/.")
    ] = Path("data/raw"),
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", help="Root for georef.json and network.gpkg."),
    ] = Path("data/output"),
    georef: Annotated[
        bool,
        typer.Option("--georef/--no-georef", help="Georeference to EPSG:2180 (default on)."),
    ] = True,
) -> None:
    """Extract an EPANET network with WNTR and georeference it into nodes.csv / edges.csv."""
    from etl.extract import ExtractError, GeorefOptions
    from etl.extract import extract as run_extract
    from etl.georef import LENGTH_TOLERANCE, GeorefError

    options = None
    if georef:
        settings = get_settings()
        options = GeorefOptions(
            origin_x=settings.georef_origin_x,
            origin_y=settings.georef_origin_y,
            rotation_deg=settings.georef_rotation_deg,
            scale=settings.georef_scale,
        )
    try:
        result = run_extract(network, out_dir, options, output_dir)
    except (ExtractError, GeorefError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Network {result.network}")
    for label, df, column in (
        ("nodes", result.nodes, "node_type"),
        ("edges", result.edges, "edge_type"),
    ):
        counts = ", ".join(f"{k}={v}" for k, v in sorted(df[column].value_counts().items()))
        typer.echo(f"  {label}: {len(df)} ({counts})")
    if result.georef is not None:
        p, lr = result.georef.params, result.georef.lengths
        typer.echo(
            f"  georef: EPSG:{p.srid}, scale {p.scale:.3f} m/unit, rotation {p.rotation_deg} deg, "
            f"centre ({p.origin_x:.0f}, {p.origin_y:.0f})"
        )
        typer.echo(
            f"  lengths: {lr.outside_tolerance} of {lr.pipes} pipes differ from EPANET by more "
            f"than {LENGTH_TOLERANCE:.0%} (max {lr.max_rel_diff:.0%}); "
            "length_m = geometric, original in length_m_epanet"
        )
        typer.echo(f"  wrote {result.georef_path} and {result.gpkg_path}")
    else:
        typer.echo("  geometry in local EPANET coordinates (--no-georef)")
    typer.secho(f"Wrote {result.nodes_path} and {result.edges_path}", fg=typer.colors.GREEN)


@app.command()
def inject(
    network: NetworkOpt = "Net3",
    rate: Annotated[
        float, typer.Option(help="Share of objects to corrupt, per error type (0-1].")
    ] = 0.05,
    seed: SeedOpt = 42,
    types: Annotated[
        str | None, typer.Option(help="Comma-separated error types (default: all).")
    ] = None,
    add_valves: Annotated[
        float,
        typer.Option(
            "--add-valves",
            min=0.0,
            max=1.0,
            help="Share of pipes that get a synthetic isolation valve (0 = none).",
        ),
    ] = 0.0,
    raw_dir: Annotated[
        Path, typer.Option("--raw-dir", help="Root of the clean extracted networks.")
    ] = Path("data/raw"),
    out_dir: Annotated[
        Path,
        typer.Option("--out-dir", help="Output root; files go to <out-dir>/<network>/<seed>/."),
    ] = Path("data/injected"),
) -> None:
    """Inject synthetic errors into an extracted network and write ground_truth.csv.

    Use `--types none` for a clean copy, e.g. with `--add-valves` only.
    """
    from etl.inject import InjectError
    from etl.inject import inject as run_inject

    try:
        result = run_inject(network, seed, rate, types, raw_dir, out_dir, add_valves)
    except InjectError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    truth = result.ground_truth
    typer.echo(f"Network {result.network}, seed {result.seed}, rate {rate}")
    for (error_type, rule), group in truth.groupby(["error_type", "expected_rule"], sort=False):
        typer.echo(f"  {error_type:<22} {rule:<8} {len(group)}")
    typer.echo(f"  {'total':<31} {len(truth)}")
    if result.valves:
        typer.echo(f"  {'isolation valves':<31} {len(result.valves)} (not errors, no ground truth)")
    typer.secho(f"Wrote {result.out_dir}", fg=typer.colors.GREEN)


@app.command("load-raw")
def load_raw(
    network: NetworkOpt = "Net3",
    seed: Annotated[
        int | None,
        typer.Option("--seed", help="Load the injected dataset with this seed (default: clean)."),
    ] = None,
    source: Annotated[
        Path | None,
        typer.Option(help="Directory with nodes.csv and edges.csv (overrides --network/--seed)."),
    ] = None,
    raw_dir: Annotated[
        Path, typer.Option("--raw-dir", help="Root of the clean extracted networks.")
    ] = Path("data/raw"),
    injected_dir: Annotated[
        Path, typer.Option("--injected-dir", help="Root of the injected datasets.")
    ] = Path("data/injected"),
) -> None:
    """Load CSV files into the PostGIS `raw` schema with a new run_id."""
    import psycopg

    from etl.load_raw import LoadError, resolve_source
    from etl.load_raw import load_raw as run_load

    try:
        files = resolve_source(network, seed, source, raw_dir, injected_dir)
        with psycopg.connect(get_settings().pg_conninfo, autocommit=True) as conn:
            result = run_load(conn, files)
    except LoadError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except psycopg.OperationalError as exc:
        typer.secho(
            f"Cannot connect to PostGIS ({str(exc).splitlines()[0]}). "
            "Start it with `docker compose up -d` and check `hdised doctor`.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1) from exc

    seed_txt = "clean" if files.seed is None else f"seed {files.seed}"
    typer.echo(f"Network {files.network} ({seed_txt}) from {files.directory}")
    for table, rows in result.rows.items():
        typer.echo(f"  raw.{table:<6} {rows} rows  sha256 {result.sha256[table][:12]}")
    typer.secho(f"Loaded as run_id {result.run_id}", fg=typer.colors.GREEN)


@app.command()
def transform(
    run_id: Annotated[
        int | None,
        typer.Option("--run-id", help="Raw run to validate (default: the latest load)."),
    ] = None,
) -> None:
    """Run dbt: staging, validation rules, quality gate and marts; print the results."""
    from etl.transform import TransformError
    from etl.transform import transform as run_transform

    try:
        result = run_transform(get_settings(), run_id)
    except TransformError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    run_txt = "latest run" if run_id is None else f"run {run_id}"
    typer.echo(f"Validation of {run_txt}: {len(result.checks)} checks")
    for rule_id, rows in result.violations().items():
        colour = typer.colors.RED if rows else typer.colors.GREEN
        typer.secho(f"  {rule_id}  {rows} violation(s)", fg=colour)
    failed = [c for c in result.checks if c.failures]
    for check in failed:
        typer.echo(f"    {check.name}: {check.failures} -> validation.{check.name}")
    total = sum(c.failures for c in result.checks)
    typer.secho(f"Total violations: {total}", fg=typer.colors.RED if total else typer.colors.GREEN)
    gate = result.gate
    if gate is not None:
        typer.echo(f"Quality gate (run {gate.run_id}, {gate.network}):")
        for kind in ("node", "edge"):
            typer.echo(
                f"  {kind}s: {gate.staging[kind]} in staging, {gate.quarantined[kind]} "
                f"quarantined, {gate.marts[kind]} in marts ({gate.warned[kind]} with warnings)"
            )
        if gate.cascaded:
            typer.echo(f"  {gate.cascaded} edge(s) held back because an end node is quarantined")


@app.command()
def report(
    run_id: Annotated[
        int | None,
        typer.Option(
            "--run-id", help="Expected run (default: the run built by the last transform)."
        ),
    ] = None,
    out_dir: Annotated[
        Path, typer.Option("--out-dir", help="Root directory of the reports.")
    ] = Path("reports"),
) -> None:
    """Write the validation error report (HTML, CSV, GeoPackage)."""
    import psycopg

    from etl.report import ReportError, write_report

    try:
        result = write_report(get_settings(), out_dir, run_id)
    except ReportError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except psycopg.OperationalError as exc:
        typer.secho(
            f"Cannot connect to PostGIS ({str(exc).splitlines()[0]}).",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1) from exc
    data = result.data
    typer.echo(
        f"Report for run {data.gate.run_id} ({data.gate.network}): "
        f"{data.total_findings} finding(s), {len(data.quarantine)} quarantined object(s)"
    )
    for kind, path in result.files.items():
        typer.echo(f"  {kind:<4} {path}")


def _print_reconciliation(reconciliation) -> None:
    typer.echo(f"Reconciliation with marts (run {reconciliation.run_id}):")
    width = max(len(c.name) for c in reconciliation.checks)
    for c in reconciliation.checks:
        mark = "OK  " if c.ok else "FAIL"
        typer.secho(
            f"  {mark} {c.name:<{width}}  PostGIS {c.postgis:g}  Neo4j {c.neo4j:g}",
            fg=typer.colors.GREEN if c.ok else typer.colors.RED,
        )


@app.command("load-graph")
def load_graph(
    run_id: Annotated[
        int | None,
        typer.Option(
            "--run-id", help="Expected run (default: the run built by the last transform)."
        ),
    ] = None,
    batch_size: Annotated[
        int, typer.Option("--batch-size", min=1, help="Rows per UNWIND batch.")
    ] = 1000,
) -> None:
    """Load the `marts` schema into Neo4j and reconcile against PostGIS."""
    import psycopg
    from neo4j.exceptions import AuthError, Neo4jError, ServiceUnavailable

    from etl.load_graph import LoadGraphError, ReconciliationError
    from etl.load_graph import load_graph as run_load

    try:
        result = run_load(get_settings(), run_id, batch_size)
    except ReconciliationError as exc:
        _print_reconciliation(exc.reconciliation)
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except LoadGraphError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except psycopg.OperationalError as exc:
        typer.secho(
            f"Cannot connect to PostGIS ({str(exc).splitlines()[0]}).",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except (ServiceUnavailable, AuthError) as exc:
        typer.secho(f"Cannot connect to Neo4j ({exc}).", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except Neo4jError as exc:
        typer.secho(
            f"Neo4j error, the graph was not changed ({exc}).", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(code=1) from exc
    typer.echo(f"Loaded run {result.run_id} ({result.network}) into Neo4j:")
    typer.echo("  nodes: " + ", ".join(f"{n} :{k}" for k, n in result.nodes.items()))
    typer.echo("  relationships: " + ", ".join(f"{n} :{k}" for k, n in result.edges.items()))
    typer.echo(
        f"  removed: {result.deleted_nodes} stale node(s), "
        f"{result.deleted_edges} stale relationship(s)"
    )
    _print_reconciliation(result.reconciliation)
    typer.secho("Graph matches marts.", fg=typer.colors.GREEN)


@app.command()
def queries(
    out: Annotated[Path, typer.Option("--out", help="Markdown file with the results.")] = Path(
        "reports/queries.md"
    ),
    param: Annotated[
        list[str] | None,
        typer.Option(
            "--param", help="Query parameter as name=value, e.g. pipe_id=114 (repeatable)."
        ),
    ] = None,
) -> None:
    """Run demonstration queries Q1-Q8 and write reports/queries.md."""
    import psycopg
    from neo4j.exceptions import AuthError, ServiceUnavailable

    from etl.queries import QueriesError, run_queries, text_table, v15_text, write_markdown

    overrides: dict[str, str] = {}
    for item in param or []:
        name, sep, value = item.partition("=")
        if not sep or not name.strip():
            typer.secho(f"--param needs name=value, got '{item}'", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        overrides[name.strip()] = value.strip()
    try:
        report = run_queries(get_settings(), overrides)
    except QueriesError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except psycopg.OperationalError as exc:
        typer.secho(
            f"Cannot connect to PostGIS ({str(exc).splitlines()[0]}).",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1) from exc
    except (ServiceUnavailable, AuthError) as exc:
        typer.secho(f"Cannot connect to Neo4j ({exc}).", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Queries on run {report.run_id} ({report.network}):")
    for r in report.results:
        q = r.query
        typer.secho(f"\n{q.name}: {q.title}", bold=True)
        typer.echo(f"  {q.proves}")
        if r.params:
            typer.echo("  params: " + ", ".join(f"{k}={v}" for k, v in r.params.items()))
        if r.error:
            typer.secho(f"  ERROR: {r.error}", fg=typer.colors.RED)
        else:
            typer.echo(text_table(r.columns, r.rows))
        if q.number == 6 and report.v15 is not None:
            typer.secho(
                v15_text(report.v15),
                fg=typer.colors.GREEN if report.v15.ok else typer.colors.RED,
            )
    path = write_markdown(report, out)
    typer.echo(f"\nWrote {path}")
    if not report.ok:
        typer.secho("Some queries or checks failed.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@app.command()
def evaluate(
    run_id: Annotated[
        int | None,
        typer.Option(
            "--run-id", help="Expected run (default: the run built by the last transform)."
        ),
    ] = None,
    ground_truth: Annotated[
        Path | None,
        typer.Option("--ground-truth", help="ground_truth.csv (default: the run's source dir)."),
    ] = None,
    out: Annotated[Path, typer.Option("--out", help="Markdown file with the results.")] = Path(
        "reports/evaluation.md"
    ),
) -> None:
    """Compute precision, recall and F1 per rule against the ground truth."""
    import psycopg

    from etl.evaluate import EvaluateError, text_table, write_markdown
    from etl.evaluate import evaluate as run_evaluate

    try:
        ev = run_evaluate(get_settings(), run_id, ground_truth)
    except EvaluateError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except psycopg.OperationalError as exc:
        typer.secho(
            f"Cannot connect to PostGIS ({str(exc).splitlines()[0]}).",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1) from exc
    kind = "clean" if ev.clean else f"seed {ev.seed}"
    typer.echo(f"Evaluation of run {ev.run_id} ({ev.network}, {kind}):")
    typer.echo(text_table(ev))
    path = write_markdown(ev, out)
    typer.echo(f"Wrote {path}")
    if ev.clean:
        if ev.error_findings:
            typer.secho(
                f"False-positive test FAILED: {ev.error_findings} ERROR finding(s).",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(code=1)
        typer.secho("False-positive test passed: no ERROR finding.", fg=typer.colors.GREEN)


@app.command("run-all")
def run_all(
    network: NetworkOpt = "Net3",
    inject_errors: Annotated[
        bool, typer.Option("--inject/--no-inject", help="Inject errors before loading.")
    ] = False,
    seed: SeedOpt = 42,
    rate: Annotated[
        float, typer.Option(help="Share of objects to corrupt, per error type (with --inject).")
    ] = 0.05,
    add_valves: Annotated[
        float,
        typer.Option(
            "--add-valves", help="Share of pipes with an isolation valve (with --inject)."
        ),
    ] = 0.2,
    data_dir: Annotated[Path, typer.Option("--data-dir", help="Data root.")] = Path("data"),
    reports_dir: Annotated[Path, typer.Option("--reports-dir", help="Reports root.")] = Path(
        "reports"
    ),
) -> None:
    """Run the whole pipeline end to end."""
    from etl.pipeline import PipelineError, PipelineOptions
    from etl.pipeline import run_all as run_pipeline

    options = PipelineOptions(
        network=network,
        inject=inject_errors,
        seed=seed,
        rate=rate,
        add_valves=add_valves,
        data_dir=data_dir,
        reports_dir=reports_dir,
    )
    kind = f"injected, seed {seed}" if inject_errors else "clean"
    typer.echo(f"run-all: {network} ({kind})")
    start = time.perf_counter()
    try:
        run_pipeline(
            get_settings(),
            options,
            on_step=lambda s: typer.echo(f"  {s.name:<10} {s.seconds:5.1f} s  {s.summary}"),
        )
    except PipelineError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.secho(f"Pipeline finished in {time.perf_counter() - start:.1f} s.", fg=typer.colors.GREEN)


@app.command("llm-report")
def llm_report(
    run_id: Annotated[
        int | None,
        typer.Option(
            "--run-id", help="Expected run (default: the run built by the last transform)."
        ),
    ] = None,
    model: Annotated[
        str | None, typer.Option("--model", help="Ollama model tag (default: settings).")
    ] = None,
    attempts: Annotated[
        int, typer.Option("--attempts", min=1, help="Drafts to try before giving up.")
    ] = 3,
    out: Annotated[Path, typer.Option("--out", help="Markdown file with the report.")] = Path(
        "reports/llm_report.md"
    ),
) -> None:
    """Describe the validation results with the local LLM; every number and ID is verified."""
    from urllib.error import HTTPError

    import psycopg

    from etl.llm.client import LLMError, OllamaClient
    from etl.llm.report import LLMReportError, write_report

    settings = get_settings()
    client = OllamaClient.from_settings(settings, model=model)
    typer.echo(f"Asking {client.model} at {client.base_url} (up to {attempts} attempt(s))...")
    try:
        report, path = write_report(
            settings, client, client.model, out, run_id=run_id, attempts=attempts
        )
    except LLMReportError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        if exc.draft:
            typer.echo(f"Last rejected draft (not written):\n{exc.draft}", err=True)
        raise typer.Exit(code=1) from exc
    except LLMError as exc:
        # only a failed connection hints at the server; HTTP errors carry their own reason
        down = isinstance(exc.__cause__, OSError) and not isinstance(exc.__cause__, HTTPError)
        hint = " (is Ollama running?)" if down else ""
        typer.secho(f"{exc}{hint}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except psycopg.OperationalError as exc:
        typer.secho(
            f"Cannot connect to PostGIS ({str(exc).splitlines()[0]}).",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1) from exc
    typer.secho(f"Report verified on attempt {report.attempts}: {path}", fg=typer.colors.GREEN)


@app.command()
def ask(
    question: Annotated[str, typer.Argument(help="Question about the network in English.")],
) -> None:
    """Answer a natural-language question with read-only Cypher generated by the local LLM."""
    _not_implemented("ask", 15)


if __name__ == "__main__":
    app()
