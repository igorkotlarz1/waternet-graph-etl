"""Evaluation of the validation rules against the injector's ground truth (Session 13).

Unit of evaluation: one object per rule (several findings of a rule on the same object
count once). For the run built by the last `hdised transform`:

* every finding of rule R is classified as
  - **TP**: its object is the object of a ground-truth row expected for R, or an ID named
    in that row's details (e.g. the cut-off nodes of a removed bridge for V15, the crossed
    pipe for V14);
  - **collateral**: not a TP, but the object is named by another ground-truth row, or
    one of its end nodes (edges), its edges (nodes) or an ID in the finding's own details
    (e.g. `near_edge`, `crossing_edges`) is the object of an injected error, e.g. a
    self-loop also has an endpoint gap (V07); this is a real defect, injected under
    another rule. IDs that only appear in ground-truth details are not expanded by a
    hop, so a misfire near an injection still counts as FP;
  - **FP**: the object was not touched by any injected error;
* a ground-truth row expected for R is detected when R reports its object (for V15: every
  cut-off node).

precision = (TP + collateral) / findings, strict precision = TP / findings,
recall = detected rows / rows, F1 from precision and recall. A clean run has no ground
truth: it is the false-positive test (no ERROR finding expected).
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from etl.config import Settings
from etl.transform import gate_summary

RULES = tuple(f"V{i:02d}" for i in range(1, 17))


class EvaluateError(RuntimeError):
    """The evaluation cannot run (no transform, other run, missing ground truth)."""


@dataclass(frozen=True)
class TruthRow:
    object_type: str
    object_id: str
    error_type: str
    expected_rule: str
    details: dict

    @property
    def related_ids(self) -> set[str]:
        """The object and every ID named in the details (nodes, edges)."""
        return {self.object_id} | set(_ids_in(self.details))

    @property
    def detection_ids(self) -> set[str]:
        """The objects the expected rule must report for this row to count as detected."""
        cut_off = self.details.get("cut_off_nodes")
        return set(cut_off) if cut_off else {self.object_id}


@dataclass(frozen=True)
class Finding:
    rule_id: str
    severity: str
    object_type: str
    object_id: str | None
    evidence: frozenset[str] = frozenset()  # IDs named in the finding's details


@dataclass
class RuleScore:
    rule_id: str
    truth_rows: int = 0
    detected: int = 0
    tp: int = 0
    collateral: int = 0
    fp: int = 0
    missed: list[str] = field(default_factory=list)
    false_positives: list[str] = field(default_factory=list)

    @property
    def findings(self) -> int:
        return self.tp + self.collateral + self.fp

    @property
    def precision(self) -> float | None:
        return (self.tp + self.collateral) / self.findings if self.findings else None

    @property
    def strict_precision(self) -> float | None:
        return self.tp / self.findings if self.findings else None

    @property
    def recall(self) -> float | None:
        return self.detected / self.truth_rows if self.truth_rows else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        if p is None or r is None:
            return None
        return 2 * p * r / (p + r) if p + r else 0.0


@dataclass
class Evaluation:
    run_id: int
    network: str
    seed: int | None
    scores: list[RuleScore]
    error_findings: int

    @property
    def clean(self) -> bool:
        return self.seed is None

    @property
    def total(self) -> RuleScore:
        """Micro-average over the rules that have ground truth or findings."""
        t = RuleScore("all")
        for s in self.scores:
            t.truth_rows += s.truth_rows
            t.detected += s.detected
            t.tp += s.tp
            t.collateral += s.collateral
            t.fp += s.fp
        return t


# --- pure scoring --------------------------------------------------------------------


def _ids_in(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [i for v in value for i in _ids_in(v)]
    if isinstance(value, dict):
        return [i for v in value.values() for i in _ids_in(v)]
    return []


def score(
    truth: list[TruthRow],
    findings: list[Finding],
    neighbours: dict[str, set[str]] | None = None,
) -> list[RuleScore]:
    """Score every rule. `neighbours` maps an object ID to its end nodes or its edges."""
    neighbours = neighbours or {}
    touched = set().union(*(row.related_ids for row in truth)) if truth else set()
    injected = {row.object_id for row in truth}
    by_rule: dict[str, set[str]] = defaultdict(set)
    reported: dict[str, set[str]] = defaultdict(set)
    for f in findings:
        if f.object_id is not None:
            reported[f.rule_id].add(f.object_id)

    scores = {rule: RuleScore(rule) for rule in RULES}
    for row in truth:
        by_rule[row.expected_rule] |= row.related_ids
        s = scores.setdefault(row.expected_rule, RuleScore(row.expected_rule))
        s.truth_rows += 1
        if row.detection_ids <= reported[row.expected_rule]:
            s.detected += 1
        else:
            s.missed.append(row.object_id)

    evidence: dict[tuple[str, str | None], set[str]] = defaultdict(set)
    for f in findings:
        evidence[(f.rule_id, f.object_id)] |= f.evidence
    for (rule, oid), named in evidence.items():
        s = scores.setdefault(rule, RuleScore(rule))
        linked = neighbours.get(oid, set()) | named if oid is not None else named
        if oid is not None and oid in by_rule[rule]:
            s.tp += 1
        elif (oid is not None and oid in touched) or linked & injected:
            s.collateral += 1
        else:
            s.fp += 1
            s.false_positives.append(oid or "(no id)")
    return sorted(scores.values(), key=lambda s: s.rule_id)


def read_truth(path: Path) -> list[TruthRow]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [
            TruthRow(
                r["object_type"],
                r["object_id"],
                r["error_type"],
                r["expected_rule"],
                json.loads(r["details"]) if r.get("details") else {},
            )
            for r in csv.DictReader(fh)
        ]


# --- warehouse -----------------------------------------------------------------------


def evaluate(
    settings: Settings, run_id: int | None = None, ground_truth: Path | None = None
) -> Evaluation:
    """Evaluate the run built by the last transform (optionally checking its run_id)."""
    import psycopg

    try:
        gate = gate_summary(settings)
    except psycopg.errors.UndefinedTable as exc:
        raise EvaluateError("No validation results yet: run `hdised transform` first.") from exc
    if not gate.run_id:
        raise EvaluateError("No validation results yet: run `hdised transform` first.")
    if run_id is not None and run_id != gate.run_id:
        raise EvaluateError(
            f"The warehouse holds the results of run {gate.run_id}, not {run_id}: "
            f"run `hdised transform --run-id {run_id}` first."
        )
    with psycopg.connect(settings.pg_conninfo) as conn:
        seed, source_dir = conn.execute(
            "select seed, source_dir from raw.runs where run_id = %s", (gate.run_id,)
        ).fetchone()
        findings = [
            Finding(rule, severity, otype, oid, frozenset(_ids_in(details)))
            for rule, severity, otype, oid, details in conn.execute(
                "select rule_id, severity, object_type, object_id, details from validation.issues"
            ).fetchall()
        ]
        edges = conn.execute(
            "select edge_id, from_node, to_node from staging.stg_edges where edge_id is not null"
        ).fetchall()
    neighbours: dict[str, set[str]] = defaultdict(set)
    for edge_id, a, b in edges:
        for node in (a, b):
            if node is not None:
                neighbours[edge_id].add(node)
                neighbours[node].add(edge_id)

    truth: list[TruthRow] = []
    if seed is not None or ground_truth is not None:
        path = ground_truth or Path(source_dir) / "ground_truth.csv"
        if not path.is_file():
            raise EvaluateError(
                f"Ground truth not found: {path} (pass --ground-truth for run {gate.run_id})."
            )
        truth = read_truth(path)
    scores = [s for s in score(truth, findings, neighbours) if s.truth_rows or s.findings] or []
    errors = len({(f.rule_id, f.object_id) for f in findings if f.severity == "ERROR"})
    return Evaluation(gate.run_id, gate.network, seed, scores, errors)


# --- output --------------------------------------------------------------------------


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def table_rows(ev: Evaluation) -> list[list[str]]:
    rows = []
    for s in [*ev.scores, ev.total]:
        rows.append(
            [
                s.rule_id,
                str(s.truth_rows),
                str(s.detected),
                str(s.findings),
                str(s.tp),
                str(s.collateral),
                str(s.fp),
                _pct(s.strict_precision),
                _pct(s.precision),
                _pct(s.recall),
                _pct(s.f1),
            ]
        )
    return rows


HEADER = [
    "rule",
    "injected",
    "detected",
    "findings",
    "TP",
    "collateral",
    "FP",
    "strict precision",
    "precision",
    "recall",
    "F1",
]


def write_markdown(ev: Evaluation, path: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    kind = "clean network (false-positive test)" if ev.clean else f"injected, seed {ev.seed}"
    out = [
        "# Validation evaluation",
        "",
        f"Network **{ev.network}**, run **{ev.run_id}** ({kind}), generated {stamp} "
        "by `hdised evaluate`.",
        "",
        "One object per rule. TP: the object (or an ID in the details) of an error injected "
        "for this rule. Collateral: the object is named by another injected error, or one "
        "of its end nodes, its edges or the IDs in its details was injected. "
        "FP: anything else. "
        "precision = (TP + collateral) / findings, strict precision = TP / findings, "
        "recall = detected / injected.",
        "",
    ]
    if ev.clean:
        verdict = "passed" if ev.error_findings == 0 else "FAILED"
        out += [
            f"**False-positive test {verdict}:** {ev.error_findings} object(s) with an ERROR "
            "finding on the clean network.",
            "",
        ]
    out += ["| " + " | ".join(HEADER) + " |", "|" + "---|" * len(HEADER)]
    out += ["| " + " | ".join(r) + " |" for r in table_rows(ev)]
    missed = [(s.rule_id, s.missed) for s in ev.scores if s.missed]
    fps = [(s.rule_id, s.false_positives) for s in ev.scores if s.false_positives]
    if missed:
        out += ["", "## Missed injected errors", ""]
        out += [f"- {rule}: {', '.join(ids)}" for rule, ids in missed]
    if fps:
        out += ["", "## False positives", ""]
        out += [f"- {rule}: {', '.join(sorted(ids))}" for rule, ids in fps]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


def text_table(ev: Evaluation) -> str:
    rows = [HEADER, *table_rows(ev)]
    widths = [max(len(r[i]) for r in rows) for i in range(len(HEADER))]
    lines = ["  ".join(c.rjust(w) for c, w in zip(r, widths, strict=True)) for r in rows]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)
