"""Tests of `etl.llm.report`: drafts are verified, regenerated with the feedback and written.

The model is a fake that records its calls, so no Ollama and no network are needed.
"""

from __future__ import annotations

import json
import re

import psycopg
import pytest

from etl.llm.client import LLMError
from etl.llm.report import (
    FACTS_FILE,
    REJECTED_FILE,
    REPORT_FILE,
    SAMPLE_IDS,
    SYSTEM_PROMPT,
    ReportResult,
    build_facts,
    build_prompt,
    generate_report,
    write_report,
)
from etl.llm.verify import Facts, Verification, verify_text
from etl.report import ReportError, rule_catalog
from etl.transform import transform

# The facts of run 7 as `build_facts` returns them: the only numbers and IDs a report may use.
FACTS = {
    "network": "Net3",
    "run_id": 7,
    "totals": {"findings": 15, "errors": 12, "warnings": 3, "rules_with_findings": 2},
    "rules": [
        {
            "rule_id": "V07",
            "rule": "edge endpoints coincide with their nodes",
            "severity": "ERROR",
            "findings": 12,
            "nodes": 0,
            "edges": 12,
            "sample_ids": ["10", "20", "J-10"],
        },
        {
            "rule_id": "V16",
            "rule": "no elevation outliers",
            "severity": "WARNING",
            "findings": 3,
            "nodes": 3,
            "edges": 0,
            "sample_ids": ["J-5", "Lake"],
        },
    ],
    "quarantine": {"nodes": 1, "edges": 2, "error": 2, "endpoint_quarantined": 1},
}

# A draft that uses only the numbers and IDs of the facts.
GOOD_DRAFT = """\
# Validation report of Net3

Run 7 has 15 findings from 2 rules: 12 errors and 3 warnings.

## V07: edge endpoints coincide with their nodes

Rule V07 (ERROR) has 12 findings on 12 edges, for example 10, 20 and J-10.

## V16: no elevation outliers

Rule V16 (WARNING) has 3 findings on 3 nodes, for example Lake and J-5.

## Quarantine

1 node and 2 edges are held back: 2 with reason error and 1 because an endpoint was quarantined.
"""

# The same draft with an invented total: 13 is in no facts.
BAD_DRAFT = GOOD_DRAFT.replace("15 findings", "13 findings")

BAD_VERIFICATION = verify_text(BAD_DRAFT, Facts.from_json(FACTS))
ACCEPTED = ReportResult(GOOD_DRAFT, True, 1, Verification((), ()))


class FakeModel:
    """Stand-in for `TextModel`: records every call and replies with the scripted drafts.

    The drafts are returned in order and the last one is repeated; an exception in their
    place is raised instead.
    """

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str | None]] = []

    @property
    def prompts(self) -> list[str]:
        """The user message of every call, in order."""
        return [prompt for prompt, _ in self.calls]

    def generate(self, prompt: str, *, system: str | None = None) -> str:
        self.calls.append((prompt, system))
        reply = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


# --- without a database -----------------------------------------------------------------


def test_generate_report_accepts_a_draft_with_only_facts():
    model = FakeModel(GOOD_DRAFT)

    result = generate_report(FACTS, model)

    assert result.ok
    assert result.text == GOOD_DRAFT
    assert result.attempts == 1
    assert len(model.calls) == 1
    prompt, system = model.calls[0]
    assert system == SYSTEM_PROMPT
    assert prompt == build_prompt(FACTS)


def test_generate_report_retries_with_the_verifier_feedback():
    model = FakeModel(BAD_DRAFT, GOOD_DRAFT)

    result = generate_report(FACTS, model)

    assert result.ok
    assert result.text == GOOD_DRAFT
    assert result.attempts == 2
    first, second = model.prompts
    assert "13" not in first  # the invented number is in no facts
    assert BAD_VERIFICATION.feedback() in second
    assert "<previous_draft>" in second
    assert BAD_DRAFT in second
    assert model.calls[1][1] == SYSTEM_PROMPT


def test_generate_report_gives_up_after_the_retries():
    model = FakeModel(BAD_DRAFT)  # invents 13 in every draft

    result = generate_report(FACTS, model, retries=2)

    assert not result.ok
    assert result.text == BAD_DRAFT
    assert result.attempts == 3
    assert len(model.calls) == 3
    assert result.verification.unknown_numbers == ("13",)
    assert all(system == SYSTEM_PROMPT for _, system in model.calls)


def test_generate_report_with_zero_retries_makes_one_call():
    model = FakeModel(BAD_DRAFT)

    result = generate_report(FACTS, model, retries=0)

    assert not result.ok
    assert result.attempts == 1
    assert len(model.calls) == 1


def test_generate_report_refuses_negative_retries():
    model = FakeModel(GOOD_DRAFT)

    with pytest.raises(ValueError, match="retries"):
        generate_report(FACTS, model, retries=-1)

    assert model.calls == []


def test_build_prompt_holds_the_facts_and_no_retry_section():
    prompt = build_prompt(FACTS)

    match = re.search(r"<facts>\n(.*)\n</facts>", prompt, flags=re.S)
    assert match and json.loads(match.group(1)) == FACTS
    assert "rejected" not in prompt
    assert "<previous_draft>" not in prompt

    retry = build_prompt(FACTS, BAD_VERIFICATION.feedback(), BAD_DRAFT)

    assert BAD_VERIFICATION.feedback() in retry
    assert f"<previous_draft>\n{BAD_DRAFT}\n</previous_draft>" in retry


def test_write_report_accepted_removes_the_rejected_draft(tmp_path):
    out_dir = tmp_path / "reports" / "Net3" / "run_7"  # created by write_report
    earlier = generate_report(FACTS, FakeModel(BAD_DRAFT))  # a generation that was rejected
    rejected = write_report(earlier, FACTS, out_dir)

    path = write_report(ACCEPTED, FACTS, out_dir)

    assert path == out_dir / REPORT_FILE
    assert path.read_text() == GOOD_DRAFT + "\n"
    assert not rejected.exists()
    assert json.loads((out_dir / FACTS_FILE).read_text()) == FACTS


@pytest.mark.parametrize(
    ("attempts", "banner"),
    [
        (3, "> REJECTED by the verifier after 3 attempts:"),
        (1, "> REJECTED by the verifier after 1 attempt:"),
    ],
    ids=["plural", "singular"],
)
def test_write_report_rejected_adds_a_banner_and_removes_the_report(tmp_path, attempts, banner):
    out_dir = tmp_path / "reports" / "Net3" / "run_7"  # created by write_report
    accepted = write_report(ACCEPTED, FACTS, out_dir)  # the report of an earlier generation
    rejected_result = ReportResult(BAD_DRAFT, False, attempts, BAD_VERIFICATION)

    path = write_report(rejected_result, FACTS, out_dir)

    assert path == out_dir / REJECTED_FILE
    feedback = BAD_VERIFICATION.feedback()
    assert path.read_text().startswith(f"{banner} {feedback}\n\n{BAD_DRAFT}")
    assert not accepted.exists()
    assert json.loads((out_dir / FACTS_FILE).read_text()) == FACTS


def test_generate_report_propagates_an_llm_error():
    model = FakeModel(LLMError("Ollama is not reachable"))

    with pytest.raises(LLMError, match="not reachable"):
        generate_report(FACTS, model)

    assert len(model.calls) == 1  # a failed request is not a rejected draft: no retry


# --- with PostGIS (skipped when it is not reachable) ------------------------------------


def test_build_facts_counts_the_findings_of_a_run(warehouse, runs):
    _, dirty = runs
    transform(warehouse, dirty)

    with psycopg.connect(warehouse.pg_conninfo) as conn:
        facts = build_facts(conn, dirty)
        # Independent oracle: the findings of the run, counted per rule.
        per_rule = conn.execute(
            "select rule_id, count(*) from validation.issues"
            " where run_id = %s group by 1 order by 1",
            (dirty,),
        ).fetchall()
        with pytest.raises(ReportError, match="not in the warehouse"):
            build_facts(conn, dirty + 10**6)

    assert facts["network"] == "Net3"
    assert facts["run_id"] == dirty
    assert [(rule["rule_id"], rule["findings"]) for rule in facts["rules"]] == per_rule
    total = sum(count for _, count in per_rule)
    assert total > 0  # the injected run has findings
    totals = facts["totals"]
    assert totals["findings"] == total
    assert totals["rules_with_findings"] == len(per_rule)
    assert totals["errors"] + totals["warnings"] == total
    catalogue = {entry["rule_id"]: entry["rule"] for entry in rule_catalog()}
    for rule in facts["rules"]:
        assert rule["rule"] == catalogue[rule["rule_id"]]
        assert rule["severity"] in {"ERROR", "WARNING", "ERROR/WARNING"}
        assert rule["nodes"] + rule["edges"] == rule["findings"]
        assert len(rule["sample_ids"]) <= SAMPLE_IDS
        assert len(set(rule["sample_ids"])) == len(rule["sample_ids"])
        assert rule["sample_ids"] == sorted(rule["sample_ids"])
    # The same structure as the FACTS fixture of this module.
    assert facts.keys() == FACTS.keys()
    assert totals.keys() == FACTS["totals"].keys()
    assert facts["quarantine"].keys() == FACTS["quarantine"].keys()
    assert {frozenset(rule) for rule in facts["rules"]} == {frozenset(r) for r in FACTS["rules"]}
    assert all(
        isinstance(count, int) for count in (*totals.values(), *facts["quarantine"].values())
    )
