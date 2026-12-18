import json

import pandas as pd
import pytest
import shapely
from typer.testing import CliRunner

from etl import cli
from etl.extract import GeorefOptions, extract
from etl.inject import (
    GAP_SHIFT,
    GROUND_TRUTH_COLUMNS,
    REGISTRY,
    InjectError,
    inject,
    inject_frames,
    parse_types,
    read_network,
)

runner = CliRunner()


@pytest.fixture(scope="module")
def raw_dir(tmp_path_factory):
    root = tmp_path_factory.mktemp("raw")
    extract("Net3", root, GeorefOptions(358900.0, 506500.0), root.parent / "out")
    return root


@pytest.fixture(scope="module")
def clean(raw_dir):
    return read_network("Net3", raw_dir)


@pytest.fixture(scope="module")
def injected(clean):
    nodes, edges = clean
    return inject_frames(nodes, edges, seed=7, rate=0.05)


def _point(wkt):
    return shapely.Point(shapely.from_wkt(wkt).coords[0])


def test_registry_has_session4_types():
    assert list(REGISTRY) == [
        "duplicate_node",
        "duplicate_record",
        "geometry_gap",
        "length_mismatch",
        "self_loop",
    ]
    assert {t.expected_rule for t in REGISTRY.values()} == {"V09", "V01", "V07", "V08", "V11"}


def test_same_seed_same_bytes(raw_dir, tmp_path):
    a = inject("Net3", 42, 0.05, None, raw_dir, tmp_path / "a")
    b = inject("Net3", 42, 0.05, None, raw_dir, tmp_path / "b")
    for name in ("nodes.csv", "edges.csv", "ground_truth.csv", "params.json"):
        assert (a.out_dir / name).read_bytes() == (b.out_dir / name).read_bytes(), name


def test_different_seed_differs(clean):
    nodes, edges = clean
    t1 = inject_frames(nodes, edges, seed=1, rate=0.05)[2]
    t2 = inject_frames(nodes, edges, seed=2, rate=0.05)[2]
    assert not t1.object_id.equals(t2.object_id)


def test_output_layout(raw_dir, tmp_path):
    result = inject("Net3", 5, 0.05, None, raw_dir, tmp_path)
    assert result.out_dir == tmp_path / "Net3" / "5"
    for name in ("nodes.csv", "edges.csv", "ground_truth.csv", "params.json"):
        assert (result.out_dir / name).is_file()
    params = json.loads((result.out_dir / "params.json").read_text())
    assert params["seed"] == 5 and params["types"] == list(REGISTRY)
    assert sum(params["counts"].values()) == len(result.ground_truth)


def test_clean_input_is_not_modified(raw_dir, clean, tmp_path):
    before = (raw_dir / "Net3" / "edges.csv").read_bytes()
    inject("Net3", 3, 0.2, None, raw_dir, tmp_path)
    assert (raw_dir / "Net3" / "edges.csv").read_bytes() == before
    nodes, _ = clean
    assert not nodes.node_id.str.endswith("_dup").any()


def test_ground_truth_shape_and_counts(clean, injected):
    nodes, edges = clean
    _, _, truth = injected
    assert tuple(truth.columns) == GROUND_TRUTH_COLUMNS
    pipes = (edges.edge_type == "PIPE").sum()
    expected = {
        "duplicate_node": round(0.05 * len(nodes)),
        "duplicate_record": round(0.05 * pipes),
        "geometry_gap": round(0.05 * pipes),
        "length_mismatch": round(0.05 * pipes),
        "self_loop": round(0.05 * pipes),
    }
    assert truth.error_type.value_counts().to_dict() == expected
    for details in truth.details:
        json.loads(details)


def test_every_change_has_a_ground_truth_row(clean, injected):
    nodes, edges = clean
    out_nodes, out_edges, truth = injected
    gt = set(zip(truth.object_type, truth.object_id, strict=True))

    new_nodes = set(out_nodes.node_id) - set(nodes.node_id)
    assert {("node", n) for n in new_nodes} <= gt

    dup_ids = out_edges.edge_id[out_edges.edge_id.duplicated()]
    assert {("edge", e) for e in dup_ids} <= gt

    merged = out_edges.drop_duplicates("edge_id").set_index("edge_id")
    base = edges.set_index("edge_id")
    changed = merged.compare(base.loc[merged.index]).index
    assert {("edge", e) for e in changed} <= gt
    # ...and every ground-truth row points at an object that really changed.
    assert len(gt) == len(new_nodes) + len(dup_ids) + len(changed)


def test_objects_get_at_most_one_error(injected):
    _, _, truth = injected
    assert not truth.duplicated(["object_type", "object_id"]).any()


def test_rates_apply_per_type_with_minimum_one(clean):
    nodes, edges = clean
    truth = inject_frames(nodes, edges, seed=1, rate=0.001)[2]
    assert truth.error_type.value_counts().to_dict() == dict.fromkeys(REGISTRY, 1)


def test_duplicate_node_breaks_v09(injected):
    out_nodes, _, truth = injected
    by_id = out_nodes.set_index("node_id")
    for obj_id, details in truth[truth.error_type == "duplicate_node"][
        ["object_id", "details"]
    ].itertuples(index=False):
        original = json.loads(details)["duplicate_of"]
        dist = _point(by_id.at[obj_id, "geom_wkt"]).distance(_point(by_id.at[original, "geom_wkt"]))
        assert 0 < dist < 0.1


def test_duplicate_record_breaks_v01(injected):
    _, out_edges, truth = injected
    ids = truth[truth.error_type == "duplicate_record"].object_id
    counts = out_edges.edge_id.value_counts()
    assert (counts[ids] == 2).all()
    assert counts.drop(ids).eq(1).all()


def test_geometry_gap_breaks_v07(injected):
    out_nodes, out_edges, truth = injected
    pts = {n: _point(w) for n, w in zip(out_nodes.node_id, out_nodes.geom_wkt, strict=True)}
    edges = out_edges.drop_duplicates("edge_id").set_index("edge_id")
    for obj_id in truth[truth.error_type == "geometry_gap"].object_id:
        line = shapely.from_wkt(edges.at[obj_id, "geom_wkt"])
        start = shapely.Point(line.coords[0]).distance(pts[edges.at[obj_id, "from_node"]])
        end = shapely.Point(line.coords[-1]).distance(pts[edges.at[obj_id, "to_node"]])
        gap = max(start, end)
        assert 0.5 < gap <= GAP_SHIFT[1] + 0.001
        assert min(start, end) == 0
        # Small enough not to trip V08 (+-10 %) at the same time.
        assert abs(line.length - edges.at[obj_id, "length_m"]) / edges.at[obj_id, "length_m"] < 0.1


def test_length_mismatch_breaks_v08(injected):
    _, out_edges, truth = injected
    edges = out_edges.drop_duplicates("edge_id").set_index("edge_id")
    for obj_id in truth[truth.error_type == "length_mismatch"].object_id:
        geo = shapely.from_wkt(edges.at[obj_id, "geom_wkt"]).length
        ratio = edges.at[obj_id, "length_m"] / geo
        assert ratio == pytest.approx(0.5, rel=1e-3) or ratio == pytest.approx(3.0, rel=1e-3)


def test_self_loop_breaks_v11(injected):
    _, out_edges, truth = injected
    edges = out_edges.drop_duplicates("edge_id").set_index("edge_id")
    ids = truth[truth.error_type == "self_loop"].object_id
    assert (edges.loc[ids, "from_node"] == edges.loc[ids, "to_node"]).all()
    others = edges.drop(ids)
    assert (others.from_node != others.to_node).all()


def test_types_filter(clean):
    nodes, edges = clean
    _, out_edges, truth = inject_frames(nodes, edges, 1, 0.05, ["self_loop"])
    assert set(truth.error_type) == {"self_loop"}
    assert len(out_edges) == len(edges)


def test_invalid_parameters(clean):
    nodes, edges = clean
    with pytest.raises(InjectError, match="Unknown error type"):
        parse_types("self_loop,no_such_error")
    with pytest.raises(InjectError, match="rate"):
        inject_frames(nodes, edges, 1, 0.0)
    with pytest.raises(InjectError, match="rate"):
        inject_frames(nodes, edges, 1, 1.5)
    with pytest.raises(InjectError, match="seed"):
        inject_frames(nodes, edges, -1, 0.05)


def test_inp_path_resolves_to_extracted_name(raw_dir, tmp_path):
    result = inject("some/dir/Net3.inp", 4, 0.05, None, raw_dir, tmp_path)
    assert result.network == "Net3"
    assert result.out_dir == tmp_path / "Net3" / "4"
    params = json.loads((result.out_dir / "params.json").read_text())
    assert params["source"] == str(raw_dir / "Net3")


def test_na_like_ids_stay_literal(raw_dir, tmp_path):
    src = tmp_path / "raw" / "NaNet"
    src.mkdir(parents=True)
    nodes = (raw_dir / "Net3" / "nodes.csv").read_text().replace("\n10,", "\nNA,", 1)
    edges = (raw_dir / "Net3" / "edges.csv").read_text().replace(",10,", ",NA,")
    (src / "nodes.csv").write_text(nodes)
    (src / "edges.csv").write_text(edges)
    n, e = read_network("NaNet", tmp_path / "raw")
    assert "NA" in set(n.node_id) and n.node_id.notna().all()
    assert "NA" in set(e.from_node) | set(e.to_node)
    result = inject("NaNet", 1, 0.05, None, tmp_path / "raw", tmp_path / "out")
    assert len(result.ground_truth) > 0


def test_missing_input_hints_extract(tmp_path):
    with pytest.raises(InjectError, match="hdised extract --network Net9"):
        read_network("Net9", tmp_path)


def test_cli_inject(raw_dir, tmp_path):
    result = runner.invoke(
        cli.app,
        [
            "inject",
            "--seed",
            "11",
            "--types",
            "length_mismatch,self_loop",
            "--raw-dir",
            str(raw_dir),
            "--out-dir",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "length_mismatch" in result.output and "V11" in result.output
    truth = pd.read_csv(tmp_path / "Net3" / "11" / "ground_truth.csv", dtype=str)
    assert set(truth.error_type) == {"length_mismatch", "self_loop"}


def test_cli_inject_errors(raw_dir, tmp_path):
    bad_type = runner.invoke(
        cli.app,
        ["inject", "--types", "nope", "--raw-dir", str(raw_dir), "--out-dir", str(tmp_path)],
    )
    assert bad_type.exit_code == 1
    missing = runner.invoke(cli.app, ["inject", "--raw-dir", str(tmp_path / "none")])
    assert missing.exit_code == 1
    valves = runner.invoke(cli.app, ["inject", "--add-valves"])
    assert valves.exit_code == cli.NOT_IMPLEMENTED_EXIT_CODE
