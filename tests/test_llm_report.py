"""Tests of `etl.llm.report`: only verified LLM text reaches the report (fake models)."""

from __future__ import annotations

import json

import pytest

from etl.llm.report import LLMReportError, generate_report, write_report
from etl.transform import transform

FACTS = {
    "network": "Net3",
    "run_id": 4,
    "total_findings": 15,
    "error_findings": 12,
    "warning_findings": 3,
    "rules": [
        {"rule_id": "V07", "severity": "ERROR", "findings": 12, "example_object_ids": ["P1"]},
        {"rule_id": "V16", "severity": "WARNING", "findings": 3, "example_object_ids": ["J7"]},
    ],
    "loaded_into_graph": {"nodes": 90, "edges": 101},
}


def _facts_in(prompt: str) -> dict:
    return json.loads(prompt.split("```json\n", 1)[1].split("\n```", 1)[0])


def _honest(facts: dict) -> str:
    """A report that uses only values from the facts, like a well-behaved model."""
    lines = [f"Run {facts['run_id']} of {facts['network']} has {facts['total_findings']} findings."]
    for severity, heading in (("ERROR", "## Errors"), ("WARNING", "## Warnings")):
        lines.append(heading)
        for rule in facts["rules"]:
            if rule["severity"] == severity:
                ids = ", ".join(rule["example_object_ids"][:2])
                lines.append(f"- {rule['rule_id']}: {rule['findings']} findings, {ids}.")
    return "\n".join(lines)


class FakeModel:
    """Returns the queued drafts in order; `None` means an honest report from the prompt."""

    def __init__(self, *drafts: str | None) -> None:
        self.drafts = list(drafts)
        self.prompts: list[str] = []

    def generate(self, prompt: str, *, system: str | None = None) -> str:
        self.prompts.append(prompt)
        draft = self.drafts.pop(0) if self.drafts else None
        return _honest(_facts_in(prompt)) if draft is None else draft


def test_a_draft_with_an_invented_number_is_rejected_and_rewritten():
    model = FakeModel("## Errors\nV07: 13 findings (P1).\n## Warnings\nV16: 3 findings.", None)
    report = generate_report(model, FACTS)
    assert report.attempts == 2
    assert "12 findings" in report.text
    # the second prompt sends the verifier's feedback and the rejected draft back
    assert "rejected" in model.prompts[1] and "13" in model.prompts[1]


def test_a_draft_that_leaves_out_findings_is_rejected():
    model = FakeModel("Net3 is clean: there are no errors.", None)
    report = generate_report(model, FACTS)
    assert report.attempts == 2
    assert "## Errors" in model.prompts[1] and "V07, V16" in model.prompts[1]


def test_no_verified_draft_fails_without_text():
    model = FakeModel(*["V07 failed on pipe P99 in 7 places."] * 3)
    with pytest.raises(LLMReportError) as exc:
        generate_report(model, FACTS, attempts=3)
    assert len(model.prompts) == 3
    assert "P99" in str(exc.value) and exc.value.draft.startswith("V07")


def test_report_on_injected_net3(warehouse, runs, tmp_path):
    """Acceptance (Session 14): a report for data with errors; invented numbers are rejected."""
    transform(warehouse, runs[1])
    out = tmp_path / "llm_report.md"

    report, path = write_report(warehouse, FakeModel(), "fake", out)
    text = path.read_text(encoding="utf-8")
    facts = json.loads(text.split("```json\n", 1)[1].split("\n```", 1)[0])
    assert report.attempts == 1 and report.text in text
    assert facts["run_id"] == runs[1] and facts["total_findings"] > 0
    assert {r["rule_id"] for r in facts["rules"]} >= {"V01", "V05", "V11", "V13", "V15"}
    assert facts["error_findings"] + facts["warning_findings"] == facts["total_findings"]
    v07 = next(r for r in facts["rules"] if r["rule_id"] == "V07")
    assert v07["severity"] == "ERROR" and sum(v07["findings_by_severity"].values()) == 12

    out.unlink()
    liar = FakeModel(*["The run has 98765 findings."] * 2)
    with pytest.raises(LLMReportError):
        write_report(warehouse, liar, "fake", out, attempts=2)
    assert not out.exists()
