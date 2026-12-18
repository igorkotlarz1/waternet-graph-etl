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
    SOURCE_TYPES,
    UNKNOWN_EDGE_TYPE,
    VALVE_OFFSET,
    VALVE_TYPE,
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


def _graph(nodes, edges):
    """Undirected adjacency over edges whose both ends exist (self-loops ignored)."""
    ids = set(nodes.node_id)
    adj = {n: set() for n in ids}
    for u, v in zip(edges.from_node, edges.to_node, strict=True):
        if u in ids and v in ids and u != v:
            adj[u].add(v)
            adj[v].add(u)
    return adj


def _components(nodes, edges):
    adj = _graph(nodes, edges)
    left, found = set(adj), []
    while left:
        stack = [left.pop()]
        comp = set(stack)
        while stack:
            for nxt in adj[stack.pop()] - comp:
                comp.add(nxt)
                stack.append(nxt)
        left -= comp
        found.append(comp)
    return found


def _rows(truth, error_type):
    rows = truth[truth.error_type == error_type]
    assert len(rows) > 0, error_type
    return [(r.object_id, json.loads(r.details), r.expected_rule) for r in rows.itertuples()]


def test_registry_has_all_ten_types():
    assert list(REGISTRY) == [
        "duplicate_node",
        "duplicate_record",
        "geometry_gap",
        "length_mismatch",
        "self_loop",
        "dangling_pipe",
        "disconnected_fragment",
        "crossing_without_node",
        "invalid_attributes",
        "broken_reference",
    ]
    assert [t.expected_rule for t in REGISTRY.values()] == [
        "V09", "V01", "V07", "V08", "V11", "V13", "V15", "V14", "V02-V04", "V05",
    ]  # fmt: skip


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
    # Pool sizes come from the clean network, even after earlier types removed pipes.
    expected = dict.fromkeys(REGISTRY, round(0.05 * pipes))
    expected["duplicate_node"] = round(0.05 * len(nodes))
    assert truth.error_type.value_counts().to_dict() == expected
    for details in truth.details:
        json.loads(details)


def test_every_change_has_a_ground_truth_row(clean, injected):
    nodes, edges = clean
    out_nodes, out_edges, truth = injected
    gt = set(zip(truth.object_type, truth.object_id, strict=True))

    # Dangling pipes end at a new node; the error is recorded on the pipe.
    end_nodes = {d["new_node"] for _, d, _ in _rows(truth, "dangling_pipe")}
    new_nodes = set(out_nodes.node_id) - set(nodes.node_id) - end_nodes
    assert {("node", n) for n in new_nodes} <= gt

    dup_ids = set(out_edges.edge_id[out_edges.edge_id.duplicated()])
    assert {("edge", e) for e in dup_ids} <= gt

    added = set(out_edges.edge_id) - set(edges.edge_id)
    removed = set(edges.edge_id) - set(out_edges.edge_id)
    assert {("edge", e) for e in added | removed} <= gt

    merged = out_edges.drop_duplicates("edge_id").set_index("edge_id")
    common = sorted(set(merged.index) & set(edges.edge_id))
    base = edges.set_index("edge_id")
    changed = set(merged.loc[common].compare(base.loc[common]).index)
    assert {("edge", e) for e in changed} <= gt
    # ...and every ground-truth row points at an object that really changed.
    assert len(gt) == len(new_nodes) + len(dup_ids) + len(added) + len(removed) + len(changed)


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


def test_dangling_pipe_breaks_v13(clean, injected):
    nodes, _ = clean
    out_nodes, out_edges, truth = injected
    pts = {n: _point(w) for n, w in zip(out_nodes.node_id, out_nodes.geom_wkt, strict=True)}
    pipes = out_edges.drop_duplicates("edge_id").set_index("edge_id")
    for edge_id, d, _ in _rows(truth, "dangling_pipe"):
        row = pipes.loc[edge_id]
        line = shapely.from_wkt(row.geom_wkt)
        col, i = ("from_node", 0) if d["endpoint"] == "start" else ("to_node", -1)
        tip = d["new_node"]
        assert row[col] == tip and tip not in set(nodes.node_id)
        assert shapely.Point(line.coords[i]).equals(pts[tip])  # no V07 at the new node
        assert row.length_m == pytest.approx(line.length, abs=1e-3)  # no V08
        degree = ((out_edges.from_node == tip) | (out_edges.to_node == tip)).sum()
        assert degree == 1
        # V13: the free end lies within 1 m of another pipe it shares no node with.
        others = out_edges[
            (
                (out_edges.from_node == d["detached_from"])
                | (out_edges.to_node == d["detached_from"])
            )
            & (out_edges.edge_id != edge_id)
        ]
        gaps = [pts[tip].distance(shapely.from_wkt(w)) for w in others.geom_wkt]
        assert 0 < min(gaps) < 1.0


def test_dangling_pipes_do_not_split_the_network(clean):
    nodes, edges = clean
    # Each dangling pipe opens one loop; Net3 has 23 independent loops, so 0.15 (18) fits.
    out_nodes, out_edges, truth = inject_frames(nodes, edges, 4, 0.15, ["dangling_pipe"])
    assert len(truth) == round(0.15 * (edges.edge_type == "PIPE").sum())
    assert len(_components(out_nodes, out_edges)) == len(_components(nodes, edges))


def test_removed_bridge_creates_a_sourceless_component(clean):
    nodes, edges = clean
    out_nodes, out_edges, truth = inject_frames(nodes, edges, 3, 0.05, ["disconnected_fragment"])
    rows = _rows(truth, "disconnected_fragment")
    before = _components(nodes, edges)
    after = _components(out_nodes, out_edges)
    assert len(after) == len(before) + len(rows)
    sources = set(out_nodes.node_id[out_nodes.node_type.isin(SOURCE_TYPES)])
    fed = set().union(*(c for c in after if c & sources))
    for edge_id, d, _ in rows:
        assert edge_id not in set(out_edges.edge_id)
        # V15: the cut-off nodes sit in components without a source (a later removal may
        # split the fragment further, so they need not form one component).
        assert d["cut_off_nodes"] and not set(d["cut_off_nodes"]) & fed


def test_disconnected_fragment_in_full_run(injected):
    # Later types (crossings, broken references) must not reconnect a fragment to a source.
    out_nodes, out_edges, truth = injected
    sources = set(out_nodes.node_id[out_nodes.node_type.isin(SOURCE_TYPES)])
    fed = set().union(*(c for c in _components(out_nodes, out_edges) if c & sources))
    for edge_id, d, _ in _rows(truth, "disconnected_fragment"):
        assert edge_id not in set(out_edges.edge_id)
        assert not set(d["cut_off_nodes"]) & fed


def test_crossing_without_node_breaks_v14(clean, injected):
    nodes, _ = clean
    out_nodes, out_edges, truth = injected
    pts = {n: _point(w) for n, w in zip(out_nodes.node_id, out_nodes.geom_wkt, strict=True)}
    edges = out_edges.drop_duplicates("edge_id").set_index("edge_id")
    for edge_id, d, _ in _rows(truth, "crossing_without_node"):
        new, target = edges.loc[edge_id], edges.loc[d["crosses"]]
        line = shapely.from_wkt(new.geom_wkt)
        assert line.crosses(shapely.from_wkt(target.geom_wkt))
        assert {new.from_node, new.to_node}.isdisjoint({target.from_node, target.to_node})
        assert {new.from_node, new.to_node} <= set(nodes.node_id)
        assert shapely.Point(line.coords[0]).equals(pts[new.from_node])
        assert shapely.Point(line.coords[-1]).equals(pts[new.to_node])
        assert new.length_m == pytest.approx(line.length, abs=1e-3)


def test_invalid_attributes_break_v02_to_v04(clean):
    nodes, edges = clean
    _, out_edges, truth = inject_frames(nodes, edges, 5, 0.3, ["invalid_attributes"])
    out = out_edges.set_index("edge_id")
    rules = set()
    for edge_id, d, rule in _rows(truth, "invalid_attributes"):
        rules.add(rule)
        row = out.loc[edge_id]
        if rule == "V04":
            assert d["field"] == "diameter_mm" and row.diameter_mm < 0
        elif rule == "V03":
            assert d["field"] == "edge_type" and row.edge_type == UNKNOWN_EDGE_TYPE
        else:
            assert rule == "V02" and d["field"] == "to_node" and pd.isna(row.to_node)
    assert rules == {"V02", "V03", "V04"}


def test_broken_reference_breaks_v05(injected):
    out_nodes, out_edges, truth = injected
    out = out_edges.drop_duplicates("edge_id").set_index("edge_id")
    for edge_id, d, _ in _rows(truth, "broken_reference"):
        assert out.at[edge_id, "to_node"] == d["missing_node"]
        assert d["missing_node"] not in set(out_nodes.node_id)


def test_ground_truth_survives_csv_round_trip(raw_dir, tmp_path):
    result = inject("Net3", 5, 0.3, "invalid_attributes", raw_dir, tmp_path)
    edges = pd.read_csv(result.out_dir / "edges.csv", dtype=str, keep_default_na=False)
    truth = result.ground_truth
    empty = truth[truth.expected_rule == "V02"]
    assert len(empty) > 0
    for edge_id in empty.object_id:
        rows = edges.loc[edges.edge_id == edge_id, "to_node"]
        assert rows.tolist() == [""], edge_id  # the edge is written once, with no to_node


def test_add_valves_keeps_a_clean_connected_network(clean):
    nodes, edges = clean
    out_nodes, out_edges, truth = inject_frames(nodes, edges, 2, 0.05, "none", valves=0.3)
    assert truth.empty
    pipes = edges[edges.edge_type == "PIPE"]
    valves = out_edges[out_edges.edge_type == "VALVE"]
    assert len(valves) == round(0.3 * len(pipes))
    assert (valves.valve_type == VALVE_TYPE).all() and (valves.status == "OPEN").all()
    assert len(_components(out_nodes, out_edges)) == len(_components(nodes, edges))
    pts = {n: _point(w) for n, w in zip(out_nodes.node_id, out_nodes.geom_wkt, strict=True)}
    for v in valves.itertuples():
        line = shapely.from_wkt(v.geom_wkt)
        assert line.length == pytest.approx(VALVE_OFFSET, abs=0.01)
        assert shapely.Point(line.coords[0]).equals(pts[v.from_node])
        assert shapely.Point(line.coords[-1]).equals(pts[v.to_node])
        pipe = out_edges[out_edges.from_node == v.to_node].iloc[0]
        pipe_line = shapely.from_wkt(pipe.geom_wkt)
        assert pipe.edge_type == "PIPE"
        assert shapely.Point(pipe_line.coords[0]).equals(pts[v.to_node])
        assert pipe.length_m == pytest.approx(pipe_line.length, abs=1e-3)
        # The shortened pipe ends more than V13's 1 m from the node the valve starts at.
        assert pts[v.from_node].distance(shapely.Point(pipe_line.coords[0])) > 1.0


def test_valve_follows_a_bend_in_the_first_metres():
    nodes = pd.DataFrame(
        {
            "node_id": ["A", "B"],
            "node_type": ["JUNCTION", "JUNCTION"],
            "elevation_m": [10.0, 12.0],
            "base_demand_lps": [0.0, 0.0],
            "geom_wkt": ["POINT (0 0)", "POINT (1 30)"],
        }
    )
    edges = pd.DataFrame(
        {
            "edge_id": ["P"],
            "edge_type": ["PIPE"],
            "from_node": ["A"],
            "to_node": ["B"],
            "length_m": [31.0],
            "length_m_epanet": [31.0],
            "diameter_mm": [150.0],
            "roughness": [100.0],
            "status": ["OPEN"],
            "valve_type": [None],
            "geom_wkt": ["LINESTRING (0 0, 1 0, 1 30)"],
        }
    )
    _, out_edges, _ = inject_frames(nodes, edges, 1, 0.05, "none", valves=1.0)
    valve = out_edges[out_edges.edge_type == "VALVE"].iloc[0]
    line = shapely.from_wkt(valve.geom_wkt)
    assert list(line.coords) == [(0, 0), (1, 0), (1, 2)]  # follows the bend, no shortcut
    assert line.length == pytest.approx(VALVE_OFFSET)


def test_add_valves_with_errors_and_params(raw_dir, tmp_path):
    result = inject("Net3", 6, 0.05, None, raw_dir, tmp_path, valves=0.1)
    params = json.loads((result.out_dir / "params.json").read_text())
    assert params["add_valves"] == 0.1
    assert params["valves"] == result.valves and len(result.valves) == round(0.1 * 117)
    assert not set(result.valves) & set(result.ground_truth.object_id)


def test_types_none_without_valves_is_a_copy(clean):
    nodes, edges = clean
    out_nodes, out_edges, truth = inject_frames(nodes, edges, 1, 0.05, "none")
    assert truth.empty
    assert out_nodes.equals(nodes) and out_edges.equals(edges)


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
    with pytest.raises(InjectError, match="add-valves"):
        inject_frames(nodes, edges, 1, 0.05, valves=1.5)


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
    valves = runner.invoke(cli.app, ["inject", "--add-valves", "2"])
    assert valves.exit_code == 2  # rejected by the option's range check


def test_cli_inject_valves_only(raw_dir, tmp_path):
    result = runner.invoke(
        cli.app,
        ["inject", "--types", "none", "--add-valves", "0.2", "--seed", "3",
         "--raw-dir", str(raw_dir), "--out-dir", str(tmp_path)],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "isolation valves" in result.output
    edges = pd.read_csv(tmp_path / "Net3" / "3" / "edges.csv", dtype=str)
    assert (edges.edge_type == "VALVE").sum() == round(0.2 * 117)
