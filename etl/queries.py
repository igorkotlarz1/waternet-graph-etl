"""Demonstration queries Q1-Q8 on the Neo4j graph (Session 12).

Each query lives in `cypher/qN.cypher`. The header is made of `//` comments:

* `// QN: <title>` (first line);
* `// Proves: <what the result demonstrates>`;
* `// @param <name> = <Cypher returning one value>`: a parameter and the query that gives
  its default; a value passed on the command line wins.

The body may hold several statements separated by a `;` at the end of a line; the result of
the last one is reported. Queries run in a READ session, so they cannot change the graph
(the GDS projection of Q4 lives in memory only). After the queries, the component count of
Q6 is compared with `staging.int_components`, the model behind rule V15 in PostGIS.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from etl.config import Settings

CYPHER_DIR = Path(__file__).resolve().parent.parent / "cypher"
MAX_ROWS = 20
_FILE_RE = re.compile(r"^q(\d+)\.cypher$")
_TITLE_RE = re.compile(r"^//\s*(Q\d+):\s*(.+)$")
_PROVES_RE = re.compile(r"^//\s*Proves:\s*(.+)$")
_PARAM_RE = re.compile(r"^//\s*@param\s+(\w+)\s*=\s*(.+)$")
_SPLIT_RE = re.compile(r";\s*$", re.MULTILINE)


class QueriesError(RuntimeError):
    """The queries cannot run (bad query file, empty graph, failed query or check)."""


@dataclass(frozen=True)
class Query:
    number: int
    name: str
    title: str
    proves: str
    statements: tuple[str, ...]
    params: dict[str, str]
    path: Path

    @property
    def cypher(self) -> str:
        return ";\n".join(self.statements)


@dataclass
class QueryResult:
    query: Query
    params: dict[str, Any] = field(default_factory=dict)
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    error: str | None = None


@dataclass(frozen=True)
class V15Check:
    """Q6 against the components of `staging.int_components` (rule V15) for the same run."""

    graph_components: int
    v15_components: int
    staging_run: int | None
    quarantined: int

    @property
    def comparable(self) -> bool:
        """Equal counts are expected when the graph holds every staging object."""
        return self.quarantined == 0

    @property
    def ok(self) -> bool:
        return not self.comparable or self.graph_components == self.v15_components


@dataclass
class QueriesReport:
    run_id: int
    network: str
    results: list[QueryResult]
    v15: V15Check | None

    @property
    def ok(self) -> bool:
        return all(r.error is None for r in self.results) and (self.v15 is None or self.v15.ok)


# --- query files ---------------------------------------------------------------------


def parse_query(path: Path) -> Query:
    """Read one `qN.cypher` file: header comments and statements."""
    match = _FILE_RE.match(path.name)
    if not match:
        raise QueriesError(f"{path.name}: query files are named qN.cypher")
    lines = path.read_text(encoding="utf-8").splitlines()
    title = proves = None
    params: dict[str, str] = {}
    body: list[str] = []
    for line in lines:
        stripped = line.strip()
        if m := _TITLE_RE.match(stripped):
            title = m.group(2).strip()
        elif m := _PROVES_RE.match(stripped):
            proves = m.group(1).strip()
        elif m := _PARAM_RE.match(stripped):
            params[m.group(1)] = m.group(2).strip()
        elif not stripped.startswith("//"):
            body.append(line)
    if not title or not proves:
        raise QueriesError(f"{path.name}: the header needs '// QN: title' and '// Proves: ...'")
    statements = tuple(s.strip() for s in _SPLIT_RE.split("\n".join(body)) if s.strip())
    if not statements:
        raise QueriesError(f"{path.name}: no Cypher statement")
    number = int(match.group(1))
    return Query(number, f"Q{number}", title, proves, statements, params, path)


def load_queries(query_dir: Path = CYPHER_DIR) -> list[Query]:
    files = [p for p in query_dir.iterdir() if _FILE_RE.match(p.name)]
    if not files:
        raise QueriesError(f"No qN.cypher file in {query_dir}")
    return sorted((parse_query(p) for p in files), key=lambda q: q.number)


# --- running -------------------------------------------------------------------------


def _run_query(session, query: Query, overrides: dict[str, str]) -> QueryResult:
    from neo4j.exceptions import Neo4jError

    result = QueryResult(query)
    try:
        for name, default in query.params.items():
            if name in overrides:
                result.params[name] = overrides[name]
            else:
                rec = session.run(default).single()
                if rec is None:
                    raise QueriesError(f"no default value for ${name} (empty result)")
                result.params[name] = rec[0]
        for statement in query.statements:
            res = session.run(statement, result.params)
            result.columns = list(res.keys())
            result.rows = [list(rec.values()) for rec in res]
    except (Neo4jError, QueriesError) as exc:
        result.error = getattr(exc, "message", None) or str(exc)
    return result


def _graph_run(session) -> tuple[int, str]:
    rec = session.run(
        "MATCH (n:Node) RETURN min(n.run_id) AS run, min(n.network) AS network"
    ).single()
    if rec is None or rec["run"] is None:
        raise QueriesError("The graph is empty: run `hdised load-graph` first.")
    return int(rec["run"]), rec["network"] or "?"


def v15_components(settings: Settings) -> tuple[int, int | None, int]:
    """Components in `staging.int_components`, the staging run and the quarantined count."""
    import psycopg

    with psycopg.connect(settings.pg_conninfo) as conn:
        (components,) = conn.execute(
            "select count(distinct component_id) from staging.int_components"
        ).fetchone()
        (run,) = conn.execute("select min(run_id) from staging.stg_nodes").fetchone()
        (quarantined,) = conn.execute("select count(*) from validation.quarantine").fetchone()
    return int(components), run, int(quarantined)


def _q6_components(results: list[QueryResult]) -> int | None:
    for r in results:
        if r.query.number == 6 and r.error is None and r.rows and "components" in r.columns:
            return int(r.rows[0][r.columns.index("components")])
    return None


def run_queries(
    settings: Settings,
    overrides: dict[str, str] | None = None,
    query_dir: Path = CYPHER_DIR,
    check_v15: bool = True,
) -> QueriesReport:
    """Run every query in order (one READ session) and compare Q6 with V15."""
    from neo4j import READ_ACCESS, GraphDatabase

    queries = load_queries(query_dir)
    overrides = overrides or {}
    known = {p for q in queries for p in q.params}
    unknown = sorted(set(overrides) - known)
    if unknown:
        raise QueriesError(f"Unknown parameter(s): {', '.join(unknown)} (known: {sorted(known)})")
    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as driver:
        driver.verify_connectivity()
        with driver.session(default_access_mode=READ_ACCESS) as session:
            run_id, network = _graph_run(session)
            results = [_run_query(session, q, overrides) for q in queries]
            session.run("CALL gds.graph.drop('network', false) YIELD graphName").consume()
    v15 = None
    graph_components = _q6_components(results)
    if check_v15 and graph_components is not None:
        components, staging_run, quarantined = v15_components(settings)
        if staging_run is not None and int(staging_run) != run_id:
            raise QueriesError(
                f"The graph holds run {run_id} but staging holds run {staging_run}: "
                f"run `hdised transform --run-id {run_id}` and `hdised load-graph` first."
            )
        v15 = V15Check(graph_components, components, staging_run, quarantined)
    return QueriesReport(run_id, network, results, v15)


# --- output --------------------------------------------------------------------------


def format_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{round(value, 3):g}" if abs(value) < 1e6 else f"{value:.1f}"
    if isinstance(value, list | tuple):
        return ", ".join(format_value(v) for v in value)
    return str(value)


def text_table(columns: list[str], rows: list[list[Any]], max_rows: int = MAX_ROWS) -> str:
    if not columns:
        return "(no columns)"
    cells = [[format_value(v) for v in row] for row in rows[:max_rows]]
    widths = [max([len(c)] + [len(r[i]) for r in cells]) for i, c in enumerate(columns)]
    lines = ["  ".join(c.ljust(w) for c, w in zip(columns, widths, strict=True)).rstrip()]
    lines.append("  ".join("-" * w for w in widths))
    lines += ["  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)).rstrip() for r in cells]
    if not rows:
        lines.append("(no rows)")
    elif len(rows) > max_rows:
        lines.append(f"... {len(rows) - max_rows} more row(s)")
    return "\n".join(lines)


def _md_cell(value: Any) -> str:
    return format_value(value).replace("|", "\\|").replace("\n", " ")


def markdown_table(columns: list[str], rows: list[list[Any]], max_rows: int = MAX_ROWS) -> str:
    if not rows:
        return "_No rows._"
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(_md_cell(v) for v in row) + " |" for row in rows[:max_rows]]
    if len(rows) > max_rows:
        lines.append(f"\n_{len(rows) - max_rows} more row(s) not shown._")
    return "\n".join(lines)


def v15_text(check: V15Check) -> str:
    if check.comparable:
        verdict = "match" if check.ok else "MISMATCH"
        return (
            f"Q6 vs V15: {check.graph_components} component(s) in Neo4j, "
            f"{check.v15_components} in staging.int_components ({verdict})."
        )
    return (
        f"Q6 vs V15: {check.graph_components} component(s) in Neo4j, "
        f"{check.v15_components} in staging.int_components; not compared because "
        f"{check.quarantined} object(s) were quarantined, which removes them from the graph "
        "and can split components."
    )


def write_markdown(report: QueriesReport, path: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    out = [
        "# Demonstration queries Q1-Q8",
        "",
        f"Network **{report.network}**, run **{report.run_id}**, generated {stamp} "
        "by `hdised queries`.",
        "",
    ]
    for r in report.results:
        q = r.query
        out += [f"## {q.name}: {q.title}", "", f"**What it proves:** {q.proves}", ""]
        if r.params:
            params = ", ".join(f"`{k}` = `{format_value(v)}`" for k, v in r.params.items())
            out += [f"**Parameters:** {params}", ""]
        out += ["```cypher", q.cypher, "```", ""]
        if r.error:
            out += [f"**Error:** {r.error}", ""]
        else:
            out += [markdown_table(r.columns, r.rows), ""]
        if q.number == 6 and report.v15 is not None:
            out += [f"**{v15_text(report.v15)}**", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")
    return path
