"""Validation report of the run built by the last `hdised transform` (Session 10).

Reads `validation.issues`, `validation.quarantine` and the gate counts, and writes to
`<out_dir>/<network>/run_<run_id>/`:

* `report.html`: gate summary, per-rule summary (catalogue text from the
  `validation_rules` seed) and the list of findings and quarantined objects;
* `issues.csv`: every finding (details as JSON, geometry as WKT);
* `issues.gpkg`: layers `node_issues` (Point), `edge_issues` (LineString),
  `quarantine_nodes` and `quarantine_edges` in EPSG:2180, for a QGIS check.

The report only reads the warehouse; it never changes data.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from etl.config import Settings
from etl.transform import DBT_DIR, GateSummary, gate_summary

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
SRID = 2180
ISSUE_COLUMNS = (
    "run_id",
    "rule_id",
    "severity",
    "check_name",
    "object_type",
    "object_id",
    "line_no",
    "details",
    "geom_wkt",
)
ISSUES_SQL = """
select run_id, rule_id, severity, check_name, object_type, object_id, line_no,
       details::text, st_astext(geom)
from validation.issues
where run_id = %(run_id)s
order by rule_id, check_name, object_type, object_id nulls first, line_no
"""
# Geometry of a quarantined object: the first staging row with that ID that has one.
QUARANTINE_SQL = """
select q.object_type, q.object_id, q.reason, q.rule_ids, q.related_nodes,
       st_astext(coalesce(
           (select n.geom from staging.stg_nodes as n
             where q.object_type = 'node' and n.node_id = q.object_id and n.geom is not null
             order by n.line_no limit 1),
           (select e.geom from staging.stg_edges as e
             where q.object_type = 'edge' and e.edge_id = q.object_id and e.geom is not null
             order by e.line_no limit 1)))
from validation.quarantine as q
where q.run_id = %(run_id)s
order by q.object_type desc, q.reason, q.object_id
"""
GPKG_LAYERS = {
    # layer -> (source, object_type, geometry type)
    "node_issues": ("issues", "node", "Point"),
    "edge_issues": ("issues", "edge", "LineString"),
    "quarantine_nodes": ("quarantine", "node", "Point"),
    "quarantine_edges": ("quarantine", "edge", "LineString"),
}

GPKG_LAYERS_BY_KEY = {(src, obj): geom for src, obj, geom in GPKG_LAYERS.values()}


class ReportError(RuntimeError):
    """The warehouse does not hold the requested run (run `hdised transform` first)."""


@dataclass(frozen=True)
class RuleSummary:
    rule_id: str
    rule: str
    severity: str
    findings: int
    objects: int
    quarantined: int  # objects held back with this rule among their ERROR rules


@dataclass
class ReportData:
    gate: GateSummary
    rules: list[RuleSummary]
    issues: list[dict]
    quarantine: list[dict]
    generated_at: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds")
    )

    @property
    def total_findings(self) -> int:
        return len(self.issues)


@dataclass(frozen=True)
class ReportResult:
    out_dir: Path
    files: dict[str, Path]
    data: ReportData


def rule_catalog(dbt_dir: Path = DBT_DIR) -> list[dict[str, str]]:
    with (dbt_dir / "seeds" / "validation_rules.csv").open(newline="") as fh:
        return list(csv.DictReader(fh))


def summarize(catalog: list[dict[str, str]], issues: list[dict], quarantine: list[dict]):
    """Per-rule counts for every catalogued rule, including rules without findings."""
    out = []
    for entry in catalog:
        rid = entry["rule_id"]
        found = [i for i in issues if i["rule_id"] == rid]
        objects = {(i["object_type"], i["object_id"], i["line_no"]) for i in found}
        held = [q for q in quarantine if rid in q["rule_ids"]]
        out.append(
            RuleSummary(rid, entry["rule"], entry["severity"], len(found), len(objects), len(held))
        )
    return out


def fetch(settings: Settings, run_id: int | None = None) -> ReportData:
    """Read the gate results of the last transform; check it is the requested run."""
    import psycopg

    try:
        gate = gate_summary(settings)
    except psycopg.errors.UndefinedTable as exc:
        raise ReportError("No validation results yet: run `hdised transform` first.") from exc
    if run_id is not None and run_id != gate.run_id:
        raise ReportError(
            f"The warehouse holds the results of run {gate.run_id}, not {run_id}: "
            f"run `hdised transform --run-id {run_id}` first."
        )
    # Rows are read for the gate's run only, so a transform that finishes in between
    # cannot mix the counts of one run with the findings of another.
    params = {"run_id": gate.run_id}
    with psycopg.connect(settings.pg_conninfo) as conn:
        issues = [
            dict(zip(ISSUE_COLUMNS, row, strict=True))
            for row in conn.execute(ISSUES_SQL, params).fetchall()
        ]
        quarantine = [
            {
                "object_type": r[0],
                "object_id": r[1],
                "reason": r[2],
                "rule_ids": list(r[3]),
                "related_nodes": list(r[4]),
                "geom_wkt": r[5],
            }
            for r in conn.execute(QUARANTINE_SQL, params).fetchall()
        ]
    for issue in issues:
        issue["details"] = json.loads(issue["details"]) if issue["details"] else {}
    return ReportData(gate, summarize(rule_catalog(), issues, quarantine), issues, quarantine)


def render_html(data: ReportData) -> str:
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    env = Environment(
        loader=FileSystemLoader(TEMPLATE_DIR),
        autoescape=select_autoescape(["html", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["tojson_compact"] = lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True)
    return env.get_template("report.html.j2").render(data=data)


def write_csv(data: ReportData, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(ISSUE_COLUMNS)
        for issue in data.issues:
            row = dict(issue, details=json.dumps(issue["details"], sort_keys=True))
            writer.writerow([row[c] if row[c] is not None else "" for c in ISSUE_COLUMNS])


def _layer_frame(data: ReportData, source: str, object_type: str):
    import geopandas as gpd
    from shapely import wkt

    if source == "issues":
        rows = [
            {
                "run_id": i["run_id"],
                "rule_id": i["rule_id"],
                "severity": i["severity"],
                "check_name": i["check_name"],
                "object_id": i["object_id"],
                "line_no": i["line_no"],
                "details": json.dumps(i["details"], sort_keys=True),
                "geom_wkt": i["geom_wkt"],
            }
            for i in data.issues
            if i["object_type"] == object_type
        ]
    else:
        rows = [
            {
                "run_id": data.gate.run_id,
                "object_id": q["object_id"],
                "reason": q["reason"],
                "rule_ids": ",".join(q["rule_ids"]),
                "related_nodes": ",".join(q["related_nodes"]),
                "geom_wkt": q["geom_wkt"],
            }
            for q in data.quarantine
            if q["object_type"] == object_type
        ]
    texts = [r.pop("geom_wkt") for r in rows]
    geoms = [wkt.loads(t) if t else None for t in texts]
    # A layer holds one geometry type; a wrong-type geometry (a V06 finding, e.g. a node
    # drawn as a line) stays in issues.csv but is left out of the layer.
    allowed = {
        GPKG_LAYERS_BY_KEY[(source, object_type)],
        "Multi" + GPKG_LAYERS_BY_KEY[(source, object_type)],
    }
    geoms = [g if g is not None and g.geom_type in allowed else None for g in geoms]
    return gpd.GeoDataFrame(rows, geometry=geoms, crs=f"EPSG:{SRID}")


def write_gpkg(data: ReportData, path: Path) -> None:
    """One layer per object type; empty layers are written too, so QGIS sees all four."""
    path.unlink(missing_ok=True)
    for layer, (source, object_type, geom_type) in GPKG_LAYERS.items():
        frame = _layer_frame(data, source, object_type)
        if frame.empty:
            frame = frame.assign(object_id=[]).set_geometry([], crs=f"EPSG:{SRID}")
        frame.to_file(path, layer=layer, driver="GPKG", engine="pyogrio", geometry_type=geom_type)


def write_report(
    settings: Settings, out_dir: Path = Path("reports"), run_id: int | None = None
) -> ReportResult:
    data = fetch(settings, run_id)
    target = out_dir / data.gate.network / f"run_{data.gate.run_id}"
    target.mkdir(parents=True, exist_ok=True)
    files = {
        "html": target / "report.html",
        "csv": target / "issues.csv",
        "gpkg": target / "issues.gpkg",
    }
    files["html"].write_text(render_html(data), encoding="utf-8")
    write_csv(data, files["csv"])
    write_gpkg(data, files["gpkg"])
    return ReportResult(target, files, data)
