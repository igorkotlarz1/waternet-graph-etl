import pandas as pd
import pytest
import wntr
from typer.testing import CliRunner

from etl import cli
from etl.extract import (
    EDGE_COLUMNS,
    NODE_COLUMNS,
    ExtractError,
    edges_frame,
    extract,
    load_network,
    nodes_frame,
)

runner = CliRunner()

# Columns that must never be empty, per edge type (data model, docs/context.md section 4).
REQUIRED_NODE = ("node_id", "node_type", "elevation_m", "geom_wkt")
REQUIRED_EDGE = {
    "PIPE": ("length_m", "diameter_mm", "roughness"),
    "PUMP": (),
    "VALVE": ("diameter_mm", "valve_type"),
}


@pytest.fixture(scope="module")
def net3():
    return load_network("Net3")[1]


@pytest.fixture
def small_network():
    """Tiny network with every node and link type, a check valve and a pipe vertex."""
    wn = wntr.network.WaterNetworkModel()
    wn.add_reservoir("R1", base_head=60.0, coordinates=(0, 0))
    wn.add_junction("J1", base_demand=0.002, elevation=10.0, coordinates=(10, 0))
    wn.add_junction("J2", base_demand=0.0, elevation=12.0, coordinates=(20, 0))
    wn.add_junction("J3", base_demand=0.001, elevation=11.0, coordinates=(30, 0))
    wn.add_tank("T1", elevation=40.0, init_level=2, min_level=0, max_level=5, coordinates=(40, 0))
    wn.add_curve("C1", "HEAD", [(0.01, 30.0)])
    wn.add_pump("PU1", "R1", "J1", pump_type="HEAD", pump_parameter="C1")
    wn.add_pipe("P1", "J1", "J2", length=100.0, diameter=0.3, roughness=120.0, check_valve=True)
    wn.add_valve("V1", "J2", "J3", diameter=0.2, valve_type="PRV", initial_setting=30.0)
    wn.add_pipe("P2", "J3", "T1", length=50.0, diameter=0.25, roughness=100.0)
    wn.get_link("P2").vertices = [(35.0, 5.0)]
    wn.add_pipe("P3", "J1", "J3", length=80.0, diameter=0.15, roughness=110.0)
    wn.get_link("P3").initial_status = wntr.network.LinkStatus.Closed
    return wn


def test_counts_match_describe(net3):
    described = net3.describe(level=1)
    nodes = nodes_frame(net3)
    edges = edges_frame(net3)
    assert len(nodes) == sum(described["Nodes"].values())
    assert len(edges) == sum(described["Links"].values())
    assert (nodes.node_type == "JUNCTION").sum() == described["Nodes"]["Junctions"]
    assert (nodes.node_type == "TANK").sum() == described["Nodes"]["Tanks"]
    assert (nodes.node_type == "RESERVOIR").sum() == described["Nodes"]["Reservoirs"]
    assert (edges.edge_type == "PIPE").sum() == described["Links"]["Pipes"]
    assert (edges.edge_type == "PUMP").sum() == described["Links"]["Pumps"]
    assert (edges.edge_type == "VALVE").sum() == described["Links"]["Valves"]


def test_type_mapping(small_network):
    nodes = nodes_frame(small_network).set_index("node_id")
    edges = edges_frame(small_network).set_index("edge_id")
    assert nodes.node_type.to_dict() == {
        "J1": "JUNCTION",
        "J2": "JUNCTION",
        "J3": "JUNCTION",
        "R1": "RESERVOIR",
        "T1": "TANK",
    }
    assert edges.edge_type.to_dict() == {
        "P1": "PIPE",
        "P2": "PIPE",
        "P3": "PIPE",
        "PU1": "PUMP",
        "V1": "VALVE",
    }
    assert edges.loc["V1", "valve_type"] == "PRV"
    assert edges.loc[["P1", "PU1"], "valve_type"].isna().all()


def test_status_mapping(small_network):
    status = edges_frame(small_network).set_index("edge_id").status.to_dict()
    assert status == {"P1": "CV", "P2": "OPEN", "P3": "CLOSED", "PU1": "OPEN", "V1": "OPEN"}


def test_units_and_values(small_network):
    nodes = nodes_frame(small_network).set_index("node_id")
    edges = edges_frame(small_network).set_index("edge_id")
    assert nodes.loc["J1", "base_demand_lps"] == pytest.approx(2.0)
    assert nodes.loc["R1", "elevation_m"] == pytest.approx(60.0)  # reservoir head
    assert pd.isna(nodes.loc["T1", "base_demand_lps"])
    assert edges.loc["P1", "diameter_mm"] == pytest.approx(300.0)
    assert edges.loc["P1", "length_m"] == pytest.approx(100.0)
    assert edges.loc["V1", "diameter_mm"] == pytest.approx(200.0)
    assert pd.isna(edges.loc["PU1", "length_m"]) and pd.isna(edges.loc["PU1", "diameter_mm"])


def test_geometry(small_network):
    nodes = nodes_frame(small_network).set_index("node_id")
    edges = edges_frame(small_network).set_index("edge_id")
    assert nodes.loc["J1", "geom_wkt"] == "POINT (10 0)"
    assert edges.loc["P2", "geom_wkt"] == "LINESTRING (30 0, 35 5, 40 0)"
    assert edges.loc["P1", "from_node"] == "J1" and edges.loc["P1", "to_node"] == "J2"


@pytest.mark.parametrize("network", ["small", "Net3"])
def test_column_completeness(network, small_network, net3):
    wn = small_network if network == "small" else net3
    nodes = nodes_frame(wn)
    edges = edges_frame(wn)
    assert tuple(nodes.columns) == NODE_COLUMNS
    assert tuple(edges.columns) == EDGE_COLUMNS
    assert nodes[list(REQUIRED_NODE)].notna().all().all()
    junctions = nodes[nodes.node_type == "JUNCTION"]
    assert junctions.base_demand_lps.notna().all()
    base = ["edge_id", "edge_type", "from_node", "to_node", "status", "geom_wkt"]
    assert edges[base].notna().all().all()
    for etype, cols in REQUIRED_EDGE.items():
        subset = edges[edges.edge_type == etype]
        assert subset[list(cols)].notna().all().all(), etype
    assert set(edges.from_node) | set(edges.to_node) <= set(nodes.node_id)
    assert nodes.node_id.is_unique and edges.edge_id.is_unique


def test_extract_writes_csv_from_inp(tmp_path, small_network):
    inp = tmp_path / "Small.inp"
    wntr.network.write_inpfile(small_network, str(inp))
    result = extract(str(inp), tmp_path / "raw")
    assert result.nodes_path == tmp_path / "raw" / "Small" / "nodes.csv"
    nodes = pd.read_csv(result.nodes_path, dtype={"node_id": str})
    edges = pd.read_csv(result.edges_path, dtype={"edge_id": str})
    assert tuple(nodes.columns) == NODE_COLUMNS and len(nodes) == 5
    assert tuple(edges.columns) == EDGE_COLUMNS and len(edges) == 5
    assert set(edges.edge_type) == {"PIPE", "PUMP", "VALVE"}


def test_extract_is_deterministic(tmp_path):
    first = extract("Net3", tmp_path / "a")
    second = extract("Net3", tmp_path / "b")
    assert first.nodes_path.read_bytes() == second.nodes_path.read_bytes()
    assert first.edges_path.read_bytes() == second.edges_path.read_bytes()


def test_unknown_network():
    with pytest.raises(ExtractError, match="Unknown network"):
        load_network("NoSuchNet")
    with pytest.raises(ExtractError, match="not found"):
        load_network("missing.inp")


def test_malformed_inp_raises_extract_error(tmp_path):
    bad = tmp_path / "Bad.inp"
    bad.write_text("[JUNCTIONS]\nJ1 not-a-number\n[PIPES]\nP1 J1 J9 abc\n[END]\n")
    with pytest.raises(ExtractError, match="Cannot parse INP file"):
        load_network(str(bad))
    result = runner.invoke(
        cli.app, ["extract", "--network", str(bad), "--out-dir", str(tmp_path), "--no-georef"]
    )
    assert result.exit_code == 1


def test_cli_extract(tmp_path):
    result = runner.invoke(
        cli.app, ["extract", "--network", "Net3", "--out-dir", str(tmp_path), "--no-georef"]
    )
    assert result.exit_code == 0, result.output
    assert "PUMP=2" in result.output
    assert (tmp_path / "Net3" / "nodes.csv").is_file()
    assert (tmp_path / "Net3" / "edges.csv").is_file()


def test_cli_extract_unknown_network(tmp_path):
    result = runner.invoke(
        cli.app, ["extract", "--network", "Nope", "--out-dir", str(tmp_path), "--no-georef"]
    )
    assert result.exit_code == 1
