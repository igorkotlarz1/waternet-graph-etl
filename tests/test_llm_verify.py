"""Tests of `etl.llm.verify`: text passes only when its numbers and IDs all come from the facts."""

from __future__ import annotations

from decimal import Decimal

import pytest

from etl.llm.verify import Facts, extract_tokens, verify_text

# The facts JSON of a validation report, as `json.loads` gives it to the verifier.
FACTS = Facts.from_json(
    {
        "network": "Net3",
        "run_id": 7,
        "rules": [
            {
                "rule_id": "V07",
                "severity": "ERROR",
                "description": "pipe length > 0, DN 20-3000 mm",
                "findings": 12,
                "objects": ["10", "20", "J-10"],
            },
            {
                "rule_id": "V16",
                "severity": "WARNING",
                "findings": 3,
                "share_pct": 12.5,
                "objects": ["Lake"],
            },
        ],
        "quarantined": {"nodes": 1234, "edges": 0},
    }
)


def test_verify_text_accepts_a_report_that_uses_only_the_facts():
    report = """\
# Report for Net3

1. Rules V07-V16 were checked. Rule V07 (ERROR) has 12 findings on 10, 20 and J-10.
2. Rule V16 (WARNING) affects Lake with a share of 12.5%.

Run 7 has 1,234 quarantined nodes. The findings concern pipes of 20-3000 mm.
"""

    result = verify_text(report, FACTS)

    assert result.ok
    assert result.feedback() == ""


def test_verify_text_rejects_a_number_that_is_not_in_the_facts():
    # Acceptance criterion G9: an invented number is rejected and named in the feedback.
    result = verify_text("Rule V07 found 13 issues.", FACTS)

    assert not result.ok
    assert result.unknown_numbers == ("13",)
    assert result.unknown_ids == ()
    assert "13" in result.feedback()


@pytest.mark.parametrize(
    ("text", "invented_id"),
    [
        ("Object J-99 failed.", "J-99"),
        ("Rule V99 reported findings.", "V99"),
        ("Rules V07-V99 were checked.", "V07-V99"),
    ],
    ids=["object-id", "rule-id", "compound"],
)
def test_verify_text_rejects_an_invented_id(text, invented_id):
    result = verify_text(text, FACTS)

    assert not result.ok
    assert result.unknown_ids == (invented_id,)
    assert result.unknown_numbers == ()


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("The share is 12.50.", "12.5"),
        ("The run has 1,234 quarantined nodes.", "1234"),
        ("The share is 12.5%.", "12.5"),
        ("The number of findings was 12.", "12"),
        ("The difference is -12.", "12"),
    ],
    ids=["trailing-zero", "thousands-separator", "percent", "sentence-period", "sign"],
)
def test_verify_text_accepts_a_known_number_however_it_is_written(text, value):
    assert extract_tokens(text)[0] == [Decimal(value)]
    assert verify_text(text, FACTS).ok


def test_verify_text_does_not_read_the_digits_of_an_id_as_a_number():
    assert Decimal(16) not in FACTS.numbers  # the facts contain the ID `V16`, not the number 16

    assert extract_tokens("Rule V16 is a WARNING.") == ([], ["V16"])
    assert verify_text("Rule V16 is a WARNING.", FACTS).ok


@pytest.mark.parametrize(
    ("text", "unknown_numbers"),
    [("8) Item checked\n", ()), ("Rule V07, item 8, is checked.\n", ("8",))],
    ids=["line-start", "mid-sentence"],
)
def test_verify_text_ignores_a_list_marker_only_at_the_start_of_a_line(text, unknown_numbers):
    assert verify_text(text, FACTS).unknown_numbers == unknown_numbers


@pytest.mark.parametrize(
    ("written", "unknown_ids"),
    [("12m", ()), ("13m", ("13m",))],
    ids=["known-number", "unknown-number"],
)
def test_verify_text_checks_a_number_with_a_unit_as_its_number(written, unknown_ids):
    result = verify_text(f"The pipes are {written} long.", FACTS)

    assert result.unknown_numbers == ()
    assert result.unknown_ids == unknown_ids  # rejected as the ID token, as written


def test_verify_text_reports_unknown_tokens_once_in_order_as_written():
    text = "Rule V99 has 13 findings, 9,999 on J-99; again 13, V99 and J-99, plus 5 more."

    result = verify_text(text, FACTS)

    assert result.unknown_numbers == ("13", "9,999", "5")
    assert result.unknown_ids == ("V99", "J-99")
    assert result.feedback() == (
        "These values do not appear in the data: 13, 9,999, 5, V99, J-99. "
        "Use only numbers and IDs from the JSON."
    )


def test_extract_tokens_returns_decimals_and_ids_in_order():
    text = "# Net3\n\n1. Rule V07 has 12.50 findings on J-10; 1,234 in total, was 12."

    numbers, ids = extract_tokens(text)

    assert all(isinstance(number, Decimal) for number in numbers)
    assert [str(number) for number in numbers] == ["12.5", "1234", "12"]  # canonical form
    assert ids == ["Net3", "V07", "J-10"]


def test_from_json_collects_every_number_and_id_of_the_report_input():
    assert FACTS.numbers == frozenset(
        Decimal(written) for written in ("0", "3", "7", "10", "12", "20", "1234", "3000", "12.5")
    )
    assert {"V07", "V16", "J-10", "Net3", "Lake", "10", "20"} <= FACTS.ids


def test_from_json_ignores_booleans_and_null():
    facts = Facts.from_json({"passed": True, "failed": False, "note": None})

    assert facts.numbers == frozenset()
    assert verify_text("1 passed, 0 failed.", facts).unknown_numbers == ("1", "0")


def test_from_json_knows_a_numeric_string_as_an_id():
    assert extract_tokens("10") == ([Decimal(10)], [])  # the tokenizer finds no ID in it
    assert "10" in FACTS.ids
    assert verify_text("Node 10 is quarantined.", FACTS).ok
