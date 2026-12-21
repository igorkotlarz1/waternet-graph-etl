"""LLM report on the validation findings of one run (Session 14).

`build_facts` reduces `validation.issues` and `validation.quarantine` to a small JSON of
counts and sample IDs. `generate_report` hands that JSON to a local LLM, checks every
number and ID of the draft against it with `etl.llm.verify` and asks again with the
verifier's feedback until a draft passes or the retries run out. `write_report` stores the
facts and the last draft next to the other reports of the run, in
`<reports_dir>/<network>/run_<run_id>/`.

The LLM never detects or modifies data: this module only reads PostGIS and writes report
files.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

from etl.config import Settings, get_settings
from etl.llm.client import OllamaClient, TextModel
from etl.llm.verify import Facts, Verification, verify_text
from etl.report import ReportError, rule_catalog
from etl.transform import gate_summary

SAMPLE_IDS = 5  # distinct object IDs listed per rule
REPORTS_DIR = Path("reports")
FACTS_FILE = "llm_facts.json"
REPORT_FILE = "llm_report.md"
REJECTED_FILE = "llm_report.rejected.md"

NETWORK_SQL = "select network from raw.runs where run_id = %s"

TOTALS_SQL = """
select count(*),
       count(*) filter (where severity = 'ERROR'),
       count(*) filter (where severity = 'WARNING')
from validation.issues
where run_id = %s
"""

# Per rule: findings by object type and the first distinct object IDs in code point order.
RULES_SQL = f"""
with findings as (
    select rule_id, severity, object_type, object_id
    from validation.issues
    where run_id = %s
)
select f.rule_id,
       count(*) as findings,
       count(*) filter (where f.object_type = 'node') as nodes,
       count(*) filter (where f.object_type = 'edge') as edges,
       string_agg(distinct f.severity, '/' order by f.severity) as severity,
       (select array_agg(s.object_id order by s.object_id collate "C") from (
            select object_id from findings
            where rule_id = f.rule_id and object_id is not null
            group by object_id
            order by object_id collate "C" limit {SAMPLE_IDS}) as s) as sample_ids
from findings as f
group by f.rule_id
order by f.rule_id
"""

QUARANTINE_SQL = """
select count(*) filter (where object_type = 'node'),
       count(*) filter (where object_type = 'edge'),
       count(*) filter (where reason = 'error'),
       count(*) filter (where reason = 'endpoint_quarantined')
from validation.quarantine
where run_id = %s
"""

SYSTEM_PROMPT = """\
You write validation reports for a water-network ETL pipeline. The inconsistencies were
found by deterministic validation rules; your only task is to describe their results in
words. You never detect, rate, correct or guess data.

Write a concise Markdown report in English from the JSON facts you are given, with a few
sentences per section:
* a title, then a short summary of the totals;
* one section per rule listed in the JSON, in the same order, with the rule ID and the rule
  description as the heading;
* a closing section on the quarantine.
When the JSON lists no rule, write only the title, a summary that says so and the quarantine
section.
Return the Markdown report only: no code fence and no commentary before or after it.

Numbers and IDs:
* Use only numbers and IDs that appear in the JSON and copy them exactly as written there;
  do not reformat, round, translate or spell them out.
* Do not compute new numbers: no percentages, sums, averages, differences or rankings.
* Do not add a date, a version, a model name or any other value that is not in the JSON.

Wording:
* Say only what the facts and the rule descriptions say. Do not invent causes, fixes or
  recommendations, and use the severity given in the JSON instead of judging it yourself.
* Name objects only with IDs from the `sample_ids` of the same rule, and call them examples.
"""


@dataclass(frozen=True)
class ReportResult:
    """Outcome of generating one report.

    Attributes:
        text: The last draft: the report itself when `ok`.
        ok: Whether the verifier accepted `text`.
        attempts: Number of calls to the model, the first one included.
        verification: Verifier result for `text`.
    """

    text: str
    ok: bool
    attempts: int
    verification: Verification


def build_facts(conn: psycopg.Connection[Any], run_id: int) -> dict[str, Any]:
    """Count the findings and the quarantined objects of `run_id`.

    Args:
        conn: Open connection to the warehouse; only read here.
        run_id: Run to describe; it must exist in `raw.runs`.

    Returns:
        A JSON-serializable dict with `network`, `run_id`, `totals`, `rules` and `quarantine`.
        `rules` holds only the rules with findings, sorted by `rule_id`, with the description
        from the rule catalogue and the severity reported in the findings; `nodes` and
        `edges` count the findings by object type and add up to `findings`;
        `sample_ids` holds up to `SAMPLE_IDS` distinct object IDs without nulls, sorted.
        Every count is an int.

    Raises:
        ReportError: `run_id` is not in `raw.runs`.
    """
    network = conn.execute(NETWORK_SQL, (run_id,)).fetchone()
    if network is None:
        raise ReportError(f"Run {run_id} is not in the warehouse (run `hdised load-raw` first).")
    findings, errors, warnings = conn.execute(TOTALS_SQL, (run_id,)).fetchone()
    held_nodes, held_edges, errors_held, cascaded = conn.execute(
        QUARANTINE_SQL, (run_id,)
    ).fetchone()
    catalogue = {entry["rule_id"]: entry for entry in rule_catalog()}
    rules = []
    for rule_id, count, nodes, edges, severity, sample_ids in conn.execute(RULES_SQL, (run_id,)):
        entry = catalogue.get(rule_id, {})
        rules.append(
            {
                "rule_id": rule_id,
                "rule": entry.get("rule", ""),
                "severity": severity,
                "findings": count,
                "nodes": nodes,
                "edges": edges,
                "sample_ids": sample_ids or [],
            }
        )
    return {
        "network": network[0],
        "run_id": int(run_id),
        "totals": {
            "findings": findings,
            "errors": errors,
            "warnings": warnings,
            "rules_with_findings": len(rules),
        },
        "rules": rules,
        "quarantine": {
            "nodes": held_nodes,
            "edges": held_edges,
            "error": errors_held,
            "endpoint_quarantined": cascaded,
        },
    }


def build_prompt(
    facts: dict[str, Any], feedback: str | None = None, previous: str | None = None
) -> str:
    """Prompt asking for the report of `facts`; on a retry it also names what was rejected.

    Args:
        facts: Result of `build_facts`.
        feedback: Message of the verifier for the rejected draft.
        previous: The rejected draft.

    Returns:
        The user message for the model.
    """
    lines = [
        "Write the validation report for these facts (JSON).",
        "",
        "<facts>",
        _facts_json(facts),
        "</facts>",
    ]
    if feedback or previous is not None:
        lines += [
            "",
            "Your previous draft was rejected by an automatic verifier.",
            feedback or "",
            "Write the whole report again from the facts: remove or replace every value "
            "named in the feedback, and do not mention the rejection in the report.",
        ]
    if previous is not None:
        lines += ["", "<previous_draft>", previous, "</previous_draft>"]
    return "\n".join(lines)


def generate_report(facts: dict[str, Any], model: TextModel, retries: int = 2) -> ReportResult:
    """Generate the report for `facts`, verify it and regenerate it while it is rejected.

    Args:
        facts: Result of `build_facts`: the only numbers and IDs the report may contain.
        model: Text model asked for the report.
        retries: Number of new attempts after a rejected draft.

    Returns:
        The accepted draft, or after the last attempt the rejected draft with the values
        the verifier did not find in the facts.

    Raises:
        ValueError: `retries` is negative.
        LLMError: The model could not be reached or returned an unusable response.
    """
    if retries < 0:
        raise ValueError(f"retries must be 0 or more, not {retries}")
    known = Facts.from_json(facts)
    prompt = build_prompt(facts)
    for attempt in range(1, retries + 2):
        draft = model.generate(prompt, system=SYSTEM_PROMPT)
        verification = verify_text(draft, known)
        if verification.ok:
            return ReportResult(draft, True, attempt, verification)
        prompt = build_prompt(facts, verification.feedback(), draft)
    # retries >= 0, so the loop has run at least once.
    return ReportResult(draft, False, attempt, verification)


def write_report(result: ReportResult, facts: dict[str, Any], out_dir: Path) -> Path:
    """Write the facts and the last draft of one generation to `out_dir`.

    `llm_facts.json` always holds the facts. The draft goes to `llm_report.md` when it was
    accepted and otherwise to `llm_report.rejected.md`, below a banner with the verifier's
    feedback; the file of the other outcome is removed, so the directory shows the latest
    generation only.

    Args:
        result: Outcome of `generate_report`.
        facts: The facts the report describes.
        out_dir: Directory, created when missing; typically `reports/<network>/run_<id>`.

    Returns:
        The path of the report file written.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / FACTS_FILE).write_text(_facts_json(facts) + "\n", encoding="utf-8")
    report, rejected = out_dir / REPORT_FILE, out_dir / REJECTED_FILE
    if result.ok:
        rejected.unlink(missing_ok=True)
        report.write_text(result.text + "\n", encoding="utf-8")
        return report
    report.unlink(missing_ok=True)
    rejected.write_text(
        f"> REJECTED by the verifier after {result.attempts} "
        f"attempt{'' if result.attempts == 1 else 's'}: "
        f"{result.verification.feedback()}\n\n{result.text}\n",
        encoding="utf-8",
    )
    return rejected


def run_llm_report(
    run_id: int | None = None,
    *,
    model: TextModel | None = None,
    retries: int = 2,
    reports_dir: Path | None = None,
    settings: Settings | None = None,
) -> tuple[ReportResult, Path]:
    """Generate the LLM report of one run and write it next to the other reports.

    Args:
        run_id: Run to report on; `None` is the run built by the last `hdised transform`.
            Any other run is refused, because the warehouse holds the validation results of
            one run at a time.
        model: Text model to use; `None` builds an `OllamaClient` from `settings`.
        retries: Number of new attempts after a rejected draft.
        reports_dir: Root of the reports; `None` is `REPORTS_DIR`.
        settings: Connection settings; `None` is the global settings.

    Returns:
        The outcome of the generation and the path of the report file written.

    Raises:
        ReportError: The warehouse holds no validation results, or not those of `run_id`.
        LLMError: The model could not be reached or returned an unusable response.
        ValueError: `retries` is negative.
    """
    settings = settings if settings is not None else get_settings()
    run_id = _resolve_run(settings, run_id)
    with psycopg.connect(settings.pg_conninfo) as conn:
        facts = build_facts(conn, run_id)
    if model is None:
        model = OllamaClient.from_settings(settings)
    result = generate_report(facts, model, retries)
    out_dir = (reports_dir or REPORTS_DIR) / facts["network"] / f"run_{run_id}"
    return result, write_report(result, facts, out_dir)


def _resolve_run(settings: Settings, run_id: int | None) -> int:
    """The run to report on: `run_id`, or the run built by the last transform."""
    try:
        latest = gate_summary(settings).run_id
    except psycopg.errors.UndefinedTable as exc:
        raise ReportError("No validation results yet: run `hdised transform` first.") from exc
    if not latest:
        raise ReportError("No validation results yet: run `hdised transform` first.")
    if run_id is not None and run_id != latest:
        raise ReportError(
            f"The warehouse holds the results of run {latest}, not {run_id}: "
            f"run `hdised transform --run-id {run_id}` first."
        )
    return latest


def _facts_json(facts: dict[str, Any]) -> str:
    """The facts as indented JSON with sorted keys, as written to disk and into the prompt."""
    return json.dumps(facts, indent=2, sort_keys=True)
