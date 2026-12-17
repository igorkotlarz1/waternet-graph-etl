import math

import geopandas as gpd
import pandas as pd
import pytest
import shapely
from typer.testing import CliRunner

from etl import cli
from etl.extract import GeorefOptions, edges_frame, extract, load_network, nodes_frame
from etl.georef import (
    GeorefError,
    GeorefParams,
    build_params,
    fit_scale,
    georeference,
    write_geopackage,
)

ORIGIN = (358900.0, 506500.0)
runner = CliRunner()


@pytest.fixture(scope="module")
def net3_frames():
    wn = load_network("Net3")[1]
    return nodes_frame(wn), edges_frame(wn)


@pytest.fixture
def square():
    """Four junctions on a 10x10 local square, one pipe with a vertex, one pump."""
    nodes = pd.DataFrame(
        {
            "node_id": ["A", "B", "C", "D"],
            "node_type": ["JUNCTION"] * 4,
            "elevation_m": [1.0] * 4,
            "base_demand_lps": [0.0] * 4,
            "geom_wkt": ["POINT (0 0)", "POINT (10 0)", "POINT (10 10)", "POINT (0 10)"],
        }
    )
    edges = pd.DataFrame(
        {
            "edge_id": ["P1", "P2", "PU"],
            "edge_type": ["PIPE", "PIPE", "PUMP"],
            "from_node": ["A", "B", "D"],
            "to_node": ["B", "D", "A"],
            "length_m": [1000.0, 3000.0, None],
            "diameter_mm": [200.0, 200.0, None],
            "roughness": [100.0, 100.0, None],
            "status": ["OPEN", "OPEN", "OPEN"],
            "valve_type": [None, None, None],
            "geom_wkt": [
                "LINESTRING (0 0, 10 0)",
                "LINESTRING (10 0, 10 10, 0 10)",
                "LINESTRING (0 10, 0 0)",
            ],
        }
    )
    return nodes, edges


def _endpoint_gaps(nodes: pd.DataFrame, edges: pd.DataFrame) -> list[float]:
    pts = {n: shapely.from_wkt(w) for n, w in zip(nodes.node_id, nodes.geom_wkt, strict=True)}
    gaps = []
    for f, t, w in zip(edges.from_node, edges.to_node, edges.geom_wkt, strict=True):
        line = shapely.from_wkt(w)
        gaps.append(shapely.Point(line.coords[0]).distance(pts[f]))
        gaps.append(shapely.Point(line.coords[-1]).distance(pts[t]))
    return gaps


def test_fit_scale_is_median_ratio(square):
    _, edges = square
    # P1: 1000 m / 10 units = 100; P2: 3000 m / 20 units = 150; median of [100, 150] = 125
    assert fit_scale(edges) == pytest.approx(125.0)


def test_fit_scale_without_pipes(square):
    _, edges = square
    with pytest.raises(GeorefError):
        fit_scale(edges[edges.edge_type != "PIPE"])


def test_transform_scale_rotation_origin(square):
    nodes, edges = square
    params = build_params(nodes, edges, *ORIGIN, rotation_deg=90.0, scale=100.0)
    assert (params.local_center_x, params.local_center_y) == (5.0, 5.0)
    assert params.transform_xy(5, 5) == ORIGIN
    # (10, 5) is 5 units east of the centre: scaled to 500 m, rotated 90 deg to north.
    x, y = params.transform_xy(10, 5)
    assert x == pytest.approx(ORIGIN[0]) and y == pytest.approx(ORIGIN[1] + 500.0)


def test_endpoints_coincide_with_nodes(net3_frames):
    nodes, edges = net3_frames
    result = georeference(nodes, edges, *ORIGIN, rotation_deg=17.5)
    assert max(_endpoint_gaps(result.nodes, result.edges)) == 0.0


def test_vertices_kept_and_lengths(square):
    nodes, edges = square
    result = georeference(nodes, edges, *ORIGIN, scale=100.0)
    e = result.edges.set_index("edge_id")
    assert len(shapely.from_wkt(e.loc["P2", "geom_wkt"]).coords) == 3
    assert e.loc["P1", "length_m"] == pytest.approx(1000.0)
    assert e.loc["P2", "length_m"] == pytest.approx(2000.0)
    assert e.loc["P2", "length_m_epanet"] == pytest.approx(3000.0)
    assert pd.isna(e.loc["PU", "length_m"]) and pd.isna(e.loc["PU", "length_m_epanet"])
    assert result.lengths.pipes == 2
    assert result.lengths.outside_tolerance == 1  # P2: 2000 vs 3000 m
    assert result.lengths.worst[0][0] == "P2"


def test_geometric_length_matches_length_m(net3_frames):
    nodes, edges = net3_frames
    result = georeference(nodes, edges, *ORIGIN)
    pipes = result.edges[result.edges.edge_type == "PIPE"]
    geo = pipes.geom_wkt.map(lambda w: shapely.from_wkt(w).length)
    assert (geo - pipes.length_m).abs().max() < 0.01
    # The fitted scale reproduces the median EPANET length ratio.
    ratio = (pipes.length_m / pipes.length_m_epanet).median()
    assert ratio == pytest.approx(1.0, abs=0.01)


def test_columns_after_georef(net3_frames):
    nodes, edges = net3_frames
    result = georeference(nodes, edges, *ORIGIN)
    assert list(result.nodes.columns) == list(nodes.columns)
    cols = list(result.edges.columns)
    assert cols.index("length_m_epanet") == cols.index("length_m") + 1


def test_params_json_roundtrip(tmp_path, square):
    nodes, edges = square
    params = build_params(nodes, edges, *ORIGIN, rotation_deg=30.0)
    path = tmp_path / "georef.json"
    params.to_json(path)
    assert GeorefParams.from_json(path) == params


def test_geopackage_layers_and_crs(tmp_path, square):
    nodes, edges = square
    result = georeference(nodes, edges, *ORIGIN, scale=100.0)
    path = write_geopackage(result.nodes, result.edges, tmp_path / "n.gpkg")
    gn = gpd.read_file(path, layer="nodes")
    ge = gpd.read_file(path, layer="edges")
    assert gn.crs.to_epsg() == 2180 and ge.crs.to_epsg() == 2180
    assert len(gn) == 4 and len(ge) == 3
    assert set(ge.geom_type) == {"LineString"}
    # Writing again replaces the file instead of appending.
    write_geopackage(result.nodes, result.edges, path)
    assert len(gpd.read_file(path, layer="nodes")) == 4


def test_extract_with_georef_is_deterministic(tmp_path):
    opts = GeorefOptions(*ORIGIN, rotation_deg=10.0)
    a = extract("Net3", tmp_path / "a", opts, tmp_path / "oa")
    b = extract("Net3", tmp_path / "b", opts, tmp_path / "ob")
    assert a.edges_path.read_bytes() == b.edges_path.read_bytes()
    assert a.nodes_path.read_bytes() == b.nodes_path.read_bytes()
    assert a.georef_path.read_text() == b.georef_path.read_text()
    assert a.gpkg_path.is_file()


def test_net3_lands_near_origin(net3_frames):
    nodes, edges = net3_frames
    result = georeference(nodes, edges, *ORIGIN)
    xs, ys = zip(*(shapely.from_wkt(w).coords[0] for w in result.nodes.geom_wkt), strict=True)
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    assert math.hypot(cx - ORIGIN[0], cy - ORIGIN[1]) < 1.0


def test_cli_extract_georef(tmp_path):
    result = runner.invoke(
        cli.app,
        ["extract", "--out-dir", str(tmp_path / "raw"), "--output-dir", str(tmp_path / "out")],
    )
    assert result.exit_code == 0, result.output
    assert "EPSG:2180" in result.output
    assert (tmp_path / "out" / "Net3" / "georef.json").is_file()
    assert (tmp_path / "out" / "Net3" / "network.gpkg").is_file()
    edges = pd.read_csv(tmp_path / "raw" / "Net3" / "edges.csv")
    assert "length_m_epanet" in edges.columns


def test_failed_geopackage_write_keeps_previous_file(tmp_path, square, monkeypatch):
    nodes, edges = square
    result = georeference(nodes, edges, *ORIGIN, scale=100.0)
    path = write_geopackage(result.nodes, result.edges, tmp_path / "n.gpkg")
    before = path.read_bytes()

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(gpd.GeoDataFrame, "to_file", boom)
    with pytest.raises(OSError):
        write_geopackage(result.nodes, result.edges, path)
    assert path.read_bytes() == before
