"""Session 13: scoring of validation findings against the ground truth (no database)."""

from etl.evaluate import Finding, TruthRow, score


def _scores(truth, findings, neighbours=None):
    return {s.rule_id: s for s in score(truth, findings, neighbours)}


def test_tp_collateral_and_fp_are_told_apart():
    truth = [
        TruthRow("edge", "P1", "self_loop", "V11", {"original_to_node": "N2"}),
        TruthRow("edge", "X9", "crossing_without_node", "V14", {"crosses": "P5"}),
    ]
    findings = [
        Finding("V11", "ERROR", "edge", "P1"),  # TP
        Finding("V07", "ERROR", "edge", "P1"),  # collateral: self-loop also has a gap
        Finding("V14", "WARNING", "edge", "X9"),  # TP
        Finding("V14", "WARNING", "edge", "P5"),  # TP: the crossed pipe is in the details
        Finding("V12", "WARNING", "node", "N4"),  # collateral: its edge P1 was injected
        Finding("V13", "WARNING", "edge", "P7"),  # FP: only shares a detail node with P1
        Finding("V13", "WARNING", "edge", "P9", frozenset({"P1"})),  # collateral: near P1
        Finding("V16", "WARNING", "node", "N8"),  # FP: untouched
    ]
    s = _scores(truth, findings, {"P7": {"N2", "N3"}, "N4": {"P1", "P8"}})
    assert (s["V11"].tp, s["V11"].recall, s["V11"].precision) == (1, 1.0, 1.0)
    assert (s["V07"].tp, s["V07"].collateral, s["V07"].fp) == (0, 1, 0)
    assert (s["V14"].tp, s["V14"].strict_precision) == (2, 1.0)
    assert (s["V12"].collateral, s["V13"].collateral, s["V13"].fp) == (1, 1, 1)
    assert s["V13"].false_positives == ["P7"]
    assert (s["V16"].fp, s["V16"].precision, s["V16"].false_positives) == (1, 0.0, ["N8"])


def test_duplicates_count_once_and_misses_lower_recall():
    truth = [
        TruthRow("edge", "E1", "duplicate_record", "V01", {"copies": 2}),
        TruthRow("edge", "E2", "duplicate_record", "V01", {"copies": 2}),
    ]
    findings = [Finding("V01", "ERROR", "edge", "E1"), Finding("V01", "ERROR", "edge", "E1")]
    v01 = _scores(truth, findings)["V01"]
    assert (v01.findings, v01.detected, v01.missed) == (1, 1, ["E2"])
    assert v01.recall == 0.5 and round(v01.f1, 3) == 0.667


def test_v15_needs_every_cut_off_node():
    row = TruthRow("edge", "B1", "disconnected_fragment", "V15", {"cut_off_nodes": ["N1", "N2"]})
    partial = _scores([row], [Finding("V15", "ERROR", "node", "N1")])["V15"]
    assert partial.detected == 0 and partial.tp == 1
    full = _scores(
        [row], [Finding("V15", "ERROR", "node", "N1"), Finding("V15", "ERROR", "node", "N2")]
    )["V15"]
    assert full.detected == 1 and full.recall == 1.0


def test_clean_network_has_only_false_positives():
    s = _scores([], [Finding("V08", "WARNING", "edge", "P1")])
    assert s["V08"].fp == 1 and s["V08"].recall is None and s["V08"].f1 is None
