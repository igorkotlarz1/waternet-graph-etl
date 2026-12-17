"""Georeferencing of an extracted network from local EPANET coordinates to EPSG:2180.

EPANET coordinates use an arbitrary local system. An affine transform (uniform scale,
rotation around the network centre, offset to a chosen origin in EPSG:2180) places the
network in a real location so it can be shown in QGIS on an OSM basemap.

The scale is fitted to the pipe lengths: the median ratio of the attribute `length_m`
to the drawn (local) pipe length. Academic networks such as Net3 are drawn schematically,
so individual pipes still differ from the attribute length after scaling. To keep the
clean dataset internally consistent (ADR-009), `length_m` becomes the geometric length
in metres and the original EPANET value is kept in `length_m_epanet`.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import asdict, dataclass
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely
from shapely.geometry import LineString, Point

log = logging.getLogger(__name__)

TARGET_SRID = 2180
COORD_DECIMALS = 3  # millimetres
LENGTH_TOLERANCE = 0.10  # V08: attribute vs geometric length within +-10 %


class GeorefError(ValueError):
    """Raised when the network cannot be georeferenced."""


@dataclass(frozen=True)
class GeorefParams:
    """Affine transform: target = origin + R(rotation) * scale * (local - local_center)."""

    scale: float
    rotation_deg: float
    origin_x: float
    origin_y: float
    local_center_x: float
    local_center_y: float
    srid: int = TARGET_SRID

    def transform_xy(self, x: float, y: float) -> tuple[float, float]:
        theta = math.radians(self.rotation_deg)
        dx = (x - self.local_center_x) * self.scale
        dy = (y - self.local_center_y) * self.scale
        tx = self.origin_x + dx * math.cos(theta) - dy * math.sin(theta)
        ty = self.origin_y + dx * math.sin(theta) + dy * math.cos(theta)
        return round(tx, COORD_DECIMALS), round(ty, COORD_DECIMALS)

    def to_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")

    @classmethod
    def from_json(cls, path: Path) -> GeorefParams:
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass(frozen=True)
class LengthReport:
    """Comparison of EPANET pipe lengths with the georeferenced geometric lengths."""

    pipes: int
    outside_tolerance: int
    max_rel_diff: float
    worst: list[tuple[str, float, float]]  # (edge_id, length_m_epanet, geometric length)


@dataclass(frozen=True)
class GeorefResult:
    params: GeorefParams
    nodes: pd.DataFrame
    edges: pd.DataFrame
    lengths: LengthReport


def fit_scale(edges: pd.DataFrame) -> float:
    """Median ratio of attribute length to drawn local length over pipes (metres per unit)."""
    pipes = edges[edges.edge_type == "PIPE"]
    local = pipes.geom_wkt.map(lambda w: shapely.from_wkt(w).length)
    mask = (local > 0) & (pipes.length_m > 0)
    if not mask.any():
        raise GeorefError("Cannot fit a scale: no pipe has a positive length and geometry.")
    return float((pipes.length_m[mask] / local[mask]).median())


def build_params(
    nodes: pd.DataFrame,
    edges: pd.DataFrame,
    origin_x: float,
    origin_y: float,
    rotation_deg: float = 0.0,
    scale: float | None = None,
) -> GeorefParams:
    """Fit transform parameters; the local bounding-box centre maps to the origin."""
    bounds = shapely.total_bounds(shapely.from_wkt(nodes.geom_wkt.tolist()))
    xmin, ymin, xmax, ymax = (float(v) for v in bounds)
    return GeorefParams(
        scale=round(scale if scale is not None else fit_scale(edges), 6),
        rotation_deg=rotation_deg,
        origin_x=origin_x,
        origin_y=origin_y,
        local_center_x=round((xmin + xmax) / 2, 6),
        local_center_y=round((ymin + ymax) / 2, 6),
    )


def _wkt(geom) -> str:
    return shapely.to_wkt(geom, rounding_precision=COORD_DECIMALS, trim=True)


def transform_nodes(nodes: pd.DataFrame, params: GeorefParams) -> pd.DataFrame:
    out = nodes.copy()
    out["geom_wkt"] = [
        _wkt(Point(params.transform_xy(*shapely.from_wkt(w).coords[0]))) for w in nodes.geom_wkt
    ]
    return out


def transform_edges(
    edges: pd.DataFrame, nodes_georef: pd.DataFrame, params: GeorefParams
) -> pd.DataFrame:
    """Transform edge geometry; endpoints are taken verbatim from the georeferenced nodes.

    Adds `length_m_epanet` (original attribute) and sets `length_m` of pipes to the
    geometric length in metres.
    """
    node_xy = {
        nid: shapely.from_wkt(w).coords[0]
        for nid, w in zip(nodes_georef.node_id, nodes_georef.geom_wkt, strict=True)
    }
    geoms = []
    for from_node, to_node, wkt in zip(edges.from_node, edges.to_node, edges.geom_wkt, strict=True):
        inner = [params.transform_xy(x, y) for x, y in shapely.from_wkt(wkt).coords[1:-1]]
        geoms.append(LineString([node_xy[from_node], *inner, node_xy[to_node]]))

    out = edges.copy()
    out["geom_wkt"] = [_wkt(g) for g in geoms]
    is_pipe = out.edge_type == "PIPE"
    out["length_m_epanet"] = edges.length_m.where(is_pipe)
    geo_len = pd.Series([round(g.length, COORD_DECIMALS) for g in geoms], index=out.index)
    out["length_m"] = geo_len.where(is_pipe)
    columns = list(edges.columns)
    columns.insert(columns.index("length_m") + 1, "length_m_epanet")
    return out[columns]


def length_report(edges_georef: pd.DataFrame, top: int = 5) -> LengthReport:
    pipes = edges_georef[edges_georef.edge_type == "PIPE"]
    rel = (pipes.length_m - pipes.length_m_epanet).abs() / pipes.length_m_epanet
    outside = rel > LENGTH_TOLERANCE
    worst_idx = rel.sort_values(ascending=False).index[:top]
    worst = [
        (
            str(pipes.at[i, "edge_id"]),
            float(pipes.at[i, "length_m_epanet"]),
            float(pipes.at[i, "length_m"]),
        )
        for i in worst_idx
    ]
    return LengthReport(
        pipes=len(pipes),
        outside_tolerance=int(outside.sum()),
        max_rel_diff=float(rel.max()) if len(rel) else 0.0,
        worst=worst,
    )


def georeference(
    nodes: pd.DataFrame,
    edges: pd.DataFrame,
    origin_x: float,
    origin_y: float,
    rotation_deg: float = 0.0,
    scale: float | None = None,
) -> GeorefResult:
    """Georeference extracted nodes and edges (local WKT) into EPSG:2180."""
    params = build_params(nodes, edges, origin_x, origin_y, rotation_deg, scale)
    nodes_g = transform_nodes(nodes, params)
    edges_g = transform_edges(edges, nodes_g, params)
    report = length_report(edges_g)
    log.info(
        "Georeferenced with scale %.3f m/unit: %d of %d pipes differ from the EPANET length "
        "by more than %d %% (max %.0f %%); length_m now holds the geometric length",
        params.scale,
        report.outside_tolerance,
        report.pipes,
        LENGTH_TOLERANCE * 100,
        report.max_rel_diff * 100,
    )
    for edge_id, epanet, geo in report.worst:
        log.info("  pipe %s: EPANET %.1f m, geometric %.1f m", edge_id, epanet, geo)
    return GeorefResult(params, nodes_g, edges_g, report)


def write_geopackage(
    nodes: pd.DataFrame, edges: pd.DataFrame, path: Path, srid: int = TARGET_SRID
) -> Path:
    """Write `nodes` and `edges` layers (EPSG:`srid`) to a GeoPackage, replacing it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp.gpkg")
    tmp.unlink(missing_ok=True)
    for layer, df in (("nodes", nodes), ("edges", edges)):
        gdf = gpd.GeoDataFrame(
            df.drop(columns="geom_wkt"),
            geometry=gpd.GeoSeries.from_wkt(df.geom_wkt.tolist(), index=df.index),
            crs=f"EPSG:{srid}",
        )
        gdf.to_file(tmp, layer=layer, driver="GPKG")
    tmp.replace(path)  # the previous file survives a failed write
    return path
