"""`hdised run-all`: the whole pipeline in one command (Session 13).

extract -> [inject] -> load-raw -> transform -> report -> load-graph -> queries -> evaluate

The steps call the same functions as the single commands, in one process. The first
failing step stops the pipeline with a `PipelineError` that names it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from etl.config import Settings


class PipelineError(RuntimeError):
    def __init__(self, step: str, cause: BaseException | str) -> None:
        super().__init__(f"Step '{step}' failed: {cause}")
        self.step = step


@dataclass(frozen=True)
class StepResult:
    name: str
    seconds: float
    summary: str


@dataclass
class PipelineResult:
    run_id: int | None = None
    steps: list[StepResult] = field(default_factory=list)
    evaluation: object | None = None


@dataclass(frozen=True)
class PipelineOptions:
    network: str = "Net3"
    inject: bool = False
    seed: int = 42
    rate: float = 0.05
    add_valves: float = 0.0
    data_dir: Path = Path("data")
    reports_dir: Path = Path("reports")


def run_all(
    settings: Settings,
    options: PipelineOptions,
    on_step: Callable[[StepResult], None] | None = None,
) -> PipelineResult:
    result = PipelineResult()
    raw_dir = options.data_dir / "raw"
    injected_dir = options.data_dir / "injected"

    def step(name: str, action: Callable[[], str]) -> None:
        start = time.perf_counter()
        try:
            summary = action()
        except PipelineError:
            raise
        except Exception as exc:  # any failure stops the pipeline with the step's name
            raise PipelineError(name, exc) from exc
        done = StepResult(name, time.perf_counter() - start, summary)
        result.steps.append(done)
        if on_step:
            on_step(done)

    def do_extract() -> str:
        from etl.extract import GeorefOptions, extract

        georef = GeorefOptions(
            origin_x=settings.georef_origin_x,
            origin_y=settings.georef_origin_y,
            rotation_deg=settings.georef_rotation_deg,
            scale=settings.georef_scale,
        )
        r = extract(options.network, raw_dir, georef, options.data_dir / "output")
        return f"{len(r.nodes)} nodes, {len(r.edges)} edges -> {r.nodes_path.parent}"

    def do_inject() -> str:
        from etl.inject import inject

        r = inject(
            options.network,
            options.seed,
            options.rate,
            None,
            raw_dir,
            injected_dir,
            valves=options.add_valves,
        )
        return f"seed {r.seed}: {len(r.ground_truth)} errors, {len(r.valves)} valves -> {r.out_dir}"

    def do_load_raw() -> str:
        import psycopg

        from etl.load_raw import load_raw, resolve_source

        seed = options.seed if options.inject else None
        files = resolve_source(options.network, seed, None, raw_dir, injected_dir)
        with psycopg.connect(settings.pg_conninfo, autocommit=True) as conn:
            loaded = load_raw(conn, files)
        result.run_id = loaded.run_id
        return f"run_id {loaded.run_id}, " + ", ".join(f"{n} {t}" for t, n in loaded.rows.items())

    def do_transform() -> str:
        from etl.transform import transform

        r = transform(settings, result.run_id)
        total = sum(c.failures for c in r.checks)
        gate = r.gate
        marts = f", marts {gate.marts['node']} nodes / {gate.marts['edge']} edges" if gate else ""
        return f"{total} violation(s){marts}"

    def do_report() -> str:
        from etl.report import write_report

        r = write_report(settings, options.reports_dir, result.run_id)
        return f"{r.data.total_findings} finding(s) -> {r.out_dir}"

    def do_load_graph() -> str:
        from etl.load_graph import load_graph

        r = load_graph(settings, result.run_id)
        return (
            f"{sum(r.nodes.values())} nodes, {sum(r.edges.values())} relationships, "
            "reconciliation OK"
        )

    def do_queries() -> str:
        from etl.queries import run_queries, write_markdown

        r = run_queries(settings)
        path = write_markdown(r, options.reports_dir / "queries.md")
        failed = [x.query.name for x in r.results if x.error]
        if failed or not r.ok:
            raise PipelineError("queries", f"failed: {', '.join(failed) or 'Q6 vs V15'}")
        return f"{len(r.results)} queries -> {path}"

    def do_evaluate() -> str:
        from etl.evaluate import evaluate, write_markdown

        ev = evaluate(settings, result.run_id)
        result.evaluation = ev
        path = write_markdown(ev, options.reports_dir / "evaluation.md")
        if ev.clean:
            if ev.error_findings:
                raise PipelineError(
                    "evaluate", f"{ev.error_findings} ERROR finding(s) on the clean network"
                )
            return f"false-positive test passed -> {path}"
        t = ev.total
        return (
            f"precision {_ratio(t.precision)}, recall {_ratio(t.recall)} over "
            f"{t.truth_rows} injected errors -> {path}"
        )

    step("extract", do_extract)
    if options.inject:
        step("inject", do_inject)
    step("load-raw", do_load_raw)
    step("transform", do_transform)
    step("report", do_report)
    step("load-graph", do_load_graph)
    step("queries", do_queries)
    step("evaluate", do_evaluate)
    return result


def _ratio(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"
