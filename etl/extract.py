"""Extraction of an EPANET network (via WNTR) into `nodes.csv` and `edges.csv`.

The output follows the data model in `docs/context.md` section 4. Geometry is read in the
local EPANET coordinates and georeferenced to EPSG:2180 when `extract` gets georef options
(the `hdised extract` command passes them by default, see `etl.georef`).
WNTR stores every quantity in SI units, which are converted to the column units here
(diameter in mm, base demand in l/s).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import wntr
from wntr.library import model_library
from wntr.network import WaterNetworkModel
from wntr.network.base import Link, Node

from etl.georef import GeorefResult, georeference, write_geopackage

log = logging.getLogger(__name__)

NODE_COLUMNS: tuple[str, ...] = (
    "node_id",
    "node_type",
    "elevation_m",
    "base_demand_lps",
    "geom_wkt",
)
EDGE_COLUMNS: tuple[str, ...] = (
    "edge_id",
    "edge_type",
    "from_node",
    "to_node",
    "length_m",
    "diameter_mm",
    "roughness",
    "status",
    "valve_type",
    "geom_wkt",
)

NODE_TYPES: dict[str, str] = {
    "Junction": "JUNCTION",
    "Tank": "TANK",
    "Reservoir": "RESERVOIR",
}
EDGE_TYPES: dict[str, str] = {
    "Pipe": "PIPE",
    "Pump": "PUMP",
    "HeadPump": "PUMP",
    "PowerPump": "PUMP",
    "Valve": "VALVE",
    "PRValve": "VALVE",
    "PSValve": "VALVE",
    "PBValve": "VALVE",
    "FCValve": "VALVE",
    "TCValve": "VALVE",
    "GPValve": "VALVE",
    "PCValve": "VALVE",
}
# EPANET initial link status -> model status. ACTIVE (valve regulating) counts as OPEN.
STATUS_MAP: dict[str, str] = {
    "OPEN": "OPEN",
    "OPENED": "OPEN",
    "ACTIVE": "OPEN",
    "CLOSED": "CLOSED",
    "CV": "CV",
}

M_TO_MM = 1000.0
M3S_TO_LPS = 1000.0


class ExtractError(ValueError):
    """Raised when a network cannot be loaded or mapped to the data model."""


@dataclass(frozen=True)
class ExtractResult:
    """Paths of the written files and the extracted tables."""

    network: str
    nodes_path: Path
    edges_path: Path
    nodes: pd.DataFrame
    edges: pd.DataFrame
    georef: GeorefResult | None = None
    georef_path: Path | None = None
    gpkg_path: Path | None = None


@dataclass(frozen=True)
class GeorefOptions:
    """Where to place the network in EPSG:2180 (see `etl.georef`)."""

    origin_x: float
    origin_y: float
    rotation_deg: float = 0.0
    scale: float | None = None


def load_network(network: str) -> tuple[str, WaterNetworkModel]:
    """Load a network by WNTR library name (e.g. `Net3`) or from an `.inp` file path.

    Returns the network name (library name or file stem) and the model.
    """
    path = Path(network)
    if path.suffix.lower() == ".inp" or path.is_file():
        if not path.is_file():
            raise ExtractError(f"INP file not found: {path}")
        try:
            return path.stem, wntr.network.WaterNetworkModel(str(path))
        except Exception as exc:  # WNTR raises various parser errors for malformed files
            raise ExtractError(f"Cannot parse INP file {path}: {exc}") from exc
    if network not in model_library.model_name_list:
        known = ", ".join(sorted(model_library.model_name_list))
        raise ExtractError(f"Unknown network '{network}'. WNTR library networks: {known}")
    return network, model_library.get_model(network)


def node_type(node: Node) -> str:
    """Map a WNTR node to JUNCTION | TANK | RESERVOIR."""
    try:
        return NODE_TYPES[node.node_type]
    except KeyError as exc:
        raise ExtractError(f"Unsupported node type '{node.node_type}' ({node.name})") from exc


def edge_type(link: Link) -> str:
    """Map a WNTR link to PIPE | PUMP | VALVE."""
    try:
        return EDGE_TYPES[link.link_type]
    except KeyError as exc:
        raise ExtractError(f"Unsupported link type '{link.link_type}' ({link.name})") from exc


def link_status(link: Link) -> str:
    """Initial status as OPEN | CLOSED | CV. A pipe with a check valve is CV."""
    if getattr(link, "check_valve", False):
        return "CV"
    raw = link.initial_status.name.upper()
    try:
        return STATUS_MAP[raw]
    except KeyError as exc:
        raise ExtractError(f"Unsupported status '{raw}' ({link.name})") from exc


def _fmt(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".")


def point_wkt(xy: tuple[float, float]) -> str:
    return f"POINT ({_fmt(xy[0])} {_fmt(xy[1])})"


def linestring_wkt(points: list[tuple[float, float]]) -> str:
    return "LINESTRING (" + ", ".join(f"{_fmt(x)} {_fmt(y)}" for x, y in points) + ")"


def _node_elevation(node: Node) -> float:
    # Reservoirs have no elevation in EPANET; their fixed head is the closest equivalent.
    if node.node_type == "Reservoir":
        return float(node.base_head)
    return float(node.elevation)


def _base_demand_lps(node: Node) -> float | None:
    if node.node_type != "Junction":
        return None
    return float(node.base_demand) * M3S_TO_LPS


def nodes_frame(wn: WaterNetworkModel) -> pd.DataFrame:
    """Build the nodes table (columns `NODE_COLUMNS`, sorted by `node_id`)."""
    rows = [
        {
            "node_id": name,
            "node_type": node_type(node),
            "elevation_m": _node_elevation(node),
            "base_demand_lps": _base_demand_lps(node),
            "geom_wkt": point_wkt(node.coordinates),
        }
        for name, node in wn.nodes()
    ]
    df = pd.DataFrame(rows, columns=list(NODE_COLUMNS))
    return df.sort_values("node_id", kind="stable").reset_index(drop=True)


def edges_frame(wn: WaterNetworkModel) -> pd.DataFrame:
    """Build the edges table (columns `EDGE_COLUMNS`, sorted by `edge_id`).

    Pumps have no length or diameter; valves keep their diameter. The geometry runs from
    the start node through the link vertices to the end node (EPANET reference direction).
    """
    rows = []
    for name, link in wn.links():
        etype = edge_type(link)
        start = wn.get_node(link.start_node_name)
        end = wn.get_node(link.end_node_name)
        points = [start.coordinates, *link.vertices, end.coordinates]
        rows.append(
            {
                "edge_id": name,
                "edge_type": etype,
                "from_node": link.start_node_name,
                "to_node": link.end_node_name,
                "length_m": float(link.length) if etype == "PIPE" else None,
                "diameter_mm": float(link.diameter) * M_TO_MM if etype != "PUMP" else None,
                "roughness": float(link.roughness) if etype == "PIPE" else None,
                "status": link_status(link),
                "valve_type": link.valve_type if etype == "VALVE" else None,
                "geom_wkt": linestring_wkt(points),
            }
        )
    df = pd.DataFrame(rows, columns=list(EDGE_COLUMNS))
    return df.sort_values("edge_id", kind="stable").reset_index(drop=True)


def extract(
    network: str = "Net3",
    out_dir: Path = Path("data/raw"),
    georef: GeorefOptions | None = None,
    output_dir: Path = Path("data/output"),
) -> ExtractResult:
    """Extract `network` and write `<out_dir>/<name>/nodes.csv` and `edges.csv`.

    With `georef`, geometry is transformed to EPSG:2180, `georef.json` and `network.gpkg`
    are written to `<output_dir>/<name>/`. Without it, geometry stays in local coordinates.
    """
    name, wn = load_network(network)
    nodes = nodes_frame(wn)
    edges = edges_frame(wn)

    georef_result = georef_path = gpkg_path = None
    if georef is not None:
        georef_result = georeference(
            nodes,
            edges,
            origin_x=georef.origin_x,
            origin_y=georef.origin_y,
            rotation_deg=georef.rotation_deg,
            scale=georef.scale,
        )
        nodes, edges = georef_result.nodes, georef_result.edges
        georef_path = Path(output_dir) / name / "georef.json"
        georef_result.params.to_json(georef_path)
        gpkg_path = write_geopackage(
            nodes, edges, Path(output_dir) / name / "network.gpkg", georef_result.params.srid
        )

    target = Path(out_dir) / name
    target.mkdir(parents=True, exist_ok=True)
    nodes_path = target / "nodes.csv"
    edges_path = target / "edges.csv"
    nodes.to_csv(nodes_path, index=False, float_format="%.6f", lineterminator="\n")
    edges.to_csv(edges_path, index=False, float_format="%.6f", lineterminator="\n")
    log.info("Extracted %s: %d nodes, %d edges -> %s", name, len(nodes), len(edges), target)
    return ExtractResult(
        name, nodes_path, edges_path, nodes, edges, georef_result, georef_path, gpkg_path
    )
