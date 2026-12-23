"""LLM-written inconsistency report of the run built by the last `hdised transform` (Session 14).

The facts come from the warehouse and are deterministic: run, gate counts and, per rule with
findings, the catalogue text, severity, counts and a sample of object IDs. The LLM only turns
them into prose (ADR-006: it never detects or changes data). Every number and ID in its text
is checked by `etl.llm.verify`; a rejected draft is sent back with the verifier's feedback,
and after the last attempt the report fails instead of writing unverified text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from etl.config import Settings
from etl.llm.client import TextModel
from etl.llm.verify import Facts, Verification, verify_text

SAMPLE_IDS = 10  # object IDs listed per rule in the facts
SEVERITIES = ("ERROR", "WARNING")
SECTIONS = {"ERROR": "## Errors", "WARNING": "## Warnings"}
DEFAULT_ATTEMPTS = 3

SYSTEM_PROMPT = """\
You write the data-quality report of a water distribution network that was validated
before loading it into a graph database. You receive the validation results as JSON.
Rules:
- Use only the numbers and object IDs that appear in the JSON. Do not compute sums,
  differences or percentages and do not round: copy every number exactly as given.
- Do not invent causes, fixes or objects. Describe what the rules found.
- Write English Markdown: a short summary paragraph, one "## Errors" section for rules with
  severity ERROR, one "## Warnings" section for WARNING rules, and a "## Quality gate"
  section on what was quarantined and what reached the graph (the marts counts).
- Mention rule IDs such as V07 and a few example object IDs per rule.
- No title line and no tables."""


class LLMReportError(RuntimeError):
    """The report cannot be written (no transform results, or no verified text)."""

    def __init__(self, message: str, draft: str | None = None) -> None:
        super().__init__(message)
        self.draft = draft


def build_facts(settings: Settings, run_id: int | None = None) -> dict:
    """Read the validation results of the last transform into the facts JSON of the report."""
    from etl.report import ReportError, fetch

    try:
        data = fetch(settings, run_id)
    except ReportError as exc:
        raise LLMReportError(str(exc)) from exc
    return facts_from(data)


def facts_from(data) -> dict:
    """Facts JSON from the `etl.report.ReportData` of a run."""
    gate = data.gate
    rules = []
    for rule in data.rules:
        found = [i for i in data.issues if i["rule_id"] == rule.rule_id]
        if not found:
            continue
        ids = sorted({i["object_id"] for i in found if i["object_id"]}, key=_natural)
        # Severity as reported (the catalogue says WARNING/ERROR for V07): a rule with any
        # ERROR finding belongs in the Errors section, the split is kept per severity.
        counts = {sev: sum(1 for i in found if i["severity"] == sev) for sev in SEVERITIES}
        rules.append(
            {
                "rule_id": rule.rule_id,
                "rule": rule.rule,
                "severity": "ERROR" if counts["ERROR"] else "WARNING",
                "findings": rule.findings,
                "findings_by_severity": {sev: n for sev, n in counts.items() if n},
                "objects": rule.objects,
                "quarantined_objects": rule.quarantined,
                "example_object_ids": ids[:SAMPLE_IDS],
            }
        )
    by_severity = {sev: sum(1 for i in data.issues if i["severity"] == sev) for sev in SEVERITIES}
    return {
        "network": gate.network,
        "run_id": gate.run_id,
        "total_findings": data.total_findings,
        "error_findings": by_severity["ERROR"],
        "warning_findings": by_severity["WARNING"],
        "rules_with_findings": len(rules),
        "rules_checked": len(data.rules),
        "staging": {"nodes": gate.staging["node"], "edges": gate.staging["edge"]},
        "quarantined": {
            "nodes": gate.quarantined["node"],
            "edges": gate.quarantined["edge"],
            "edges_only_because_an_end_node_is_quarantined": gate.cascaded,
        },
        "loaded_into_graph": {"nodes": gate.marts["node"], "edges": gate.marts["edge"]},
        "loaded_with_warnings": {"nodes": gate.warned["node"], "edges": gate.warned["edge"]},
        "rules": rules,
    }


def _natural(object_id: str) -> tuple:
    """Sort key that puts `3` before `10` and keeps text IDs in order."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part)
        for part in re.split(r"(\d+)", object_id)
        if part
    )


def coverage_feedback(text: str, facts: dict) -> str:
    """What a draft leaves out: a section with findings or a rule with findings; empty if none.

    The verifier only checks numbers and IDs, so a draft such as "There are no errors."
    would pass it; this check makes every rule with findings and its section appear.
    """
    missing_sections = [
        SECTIONS[sev]
        for sev in SEVERITIES
        if facts.get(f"{sev.lower()}_findings") and SECTIONS[sev] not in text
    ]
    missing_rules = [r["rule_id"] for r in facts["rules"] if r["rule_id"] not in text]
    parts = []
    if missing_sections:
        parts.append(f"Missing sections: {', '.join(missing_sections)}.")
    if missing_rules:
        parts.append(f"Describe every rule with findings; missing: {', '.join(missing_rules)}.")
    return " ".join(parts)


def _prompt(facts_json: str, feedback: str | None, draft: str | None) -> str:
    prompt = f"Validation results:\n```json\n{facts_json}\n```\n\nWrite the report."
    if feedback:
        prompt += (
            f"\n\nYour previous draft was rejected. {feedback}\n"
            f"Rewrite it. Previous draft:\n{draft}"
        )
    return prompt


@dataclass(frozen=True)
class LLMReport:
    text: str
    attempts: int
    verification: Verification


def generate_report(
    model: TextModel, facts: dict, *, attempts: int = DEFAULT_ATTEMPTS
) -> LLMReport:
    """Ask `model` for the report until a draft passes the verifier or attempts run out.

    Raises:
        LLMReportError: No draft passed; `draft` holds the last rejected text.
    """
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    facts_json = json.dumps(facts, indent=2, ensure_ascii=False)
    known = Facts.from_json(facts)
    feedback = draft = None
    for attempt in range(1, attempts + 1):
        draft = model.generate(_prompt(facts_json, feedback, draft), system=SYSTEM_PROMPT)
        check = verify_text(draft, known)
        feedback = " ".join(f for f in (check.feedback(), coverage_feedback(draft, facts)) if f)
        if not feedback and draft:
            return LLMReport(draft, attempt, check)
        feedback = feedback or "The draft was empty."
    raise LLMReportError(
        f"No draft passed verification after {attempts} attempt(s). {feedback}", draft
    )


def render_markdown(report: LLMReport, facts: dict, model_name: str) -> str:
    generated = datetime.now(UTC).isoformat(timespec="seconds")
    return "\n".join(
        [
            f"# Validation report: {facts['network']}, run {facts['run_id']}",
            "",
            f"_Written by the local LLM `{model_name}` on {generated} from the facts below; "
            f"every number and ID was verified against them (attempt {report.attempts})._",
            "",
            report.text,
            "",
            "## Appendix: facts given to the model",
            "",
            "```json",
            json.dumps(facts, indent=2, ensure_ascii=False),
            "```",
            "",
        ]
    )


def write_report(
    settings: Settings,
    model: TextModel,
    model_name: str,
    out: Path,
    *,
    run_id: int | None = None,
    attempts: int = DEFAULT_ATTEMPTS,
) -> tuple[LLMReport, Path]:
    """Build the facts, generate a verified report and write it to `out` (Markdown)."""
    facts = build_facts(settings, run_id)
    report = generate_report(model, facts, attempts=attempts)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_markdown(report, facts, model_name), encoding="utf-8")
    return report, out
