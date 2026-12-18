"""Synthetic error injection with ground truth (docs/context.md section 6).

The injector reads an extracted, georeferenced network from `data/raw/<network>/`,
corrupts a share of its objects with registered error types and writes the result with
`ground_truth.csv` to `data/injected/<network>/<seed>/`. The ground truth is what the
validation rules are evaluated against in Session 13.

Rules of the game:
- `rate` is applied per error type: `max(1, round(rate * pool size))` objects, where the
  pool is all nodes or all pipes of the clean network.
- An object receives at most one error, so every ground-truth row is unambiguous.
- One `numpy.random.Generator` seeded with `seed` drives every random choice, and error
  types run in registry order, so the same seed always gives byte-identical output.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import shapely
from shapely.geometry import LineString, Point

log = logging.getLogger(__name__)

GROUND_TRUTH_COLUMNS: tuple[str, ...] = (
    "object_type",
    "object_id",
    "error_type",
    "expected_rule",
    "details",
)
ID_DTYPES = {"node_id": str, "edge_id": str, "from_node": str, "to_node": str}
COORD_DECIMALS = 3

# Parameters of the individual error types (metres unless stated otherwise).
DUPLICATE_NODE_SHIFT = (0.01, 0.09)  # V09 clusters points closer than 0.1 m
GAP_SHIFT = (0.6, 5.0)  # V07: > 0.5 m is an ERROR; context.md says 0.5-5 m
GAP_MIN_PIPE_LENGTH = 100.0  # keeps a 5 m shift below the 10 % V08 tolerance
LENGTH_FACTORS = (0.5, 3.0)


class InjectError(ValueError):
    """Raised for invalid parameters or missing input."""


@dataclass
class Network:
    """Mutable working copy of the network during injection."""

    nodes: pd.DataFrame  # indexed by node_id (unique)
    edges: pd.DataFrame  # indexed by edge_id (unique)
    extra_nodes: list[dict] = field(default_factory=list)
    extra_edges: list[dict] = field(default_factory=list)
    used: set[tuple[str, str]] = field(default_factory=set)

    @property
    def pipes(self) -> pd.DataFrame:
        return self.edges[self.edges.edge_type == "PIPE"]


Applier = Callable[[Network, str, np.random.Generator], tuple[str, dict]]


@dataclass(frozen=True)
class ErrorType:
    name: str
    object_type: str  # "node" | "edge"
    expected_rule: str
    pool: Callable[[Network], list[str]]  # objects the rate is computed from
    candidates: Callable[[Network], list[str]]  # objects this error may be applied to
    apply: Applier  # returns (affected object id, details)


REGISTRY: dict[str, ErrorType] = {}


def register(
    name: str,
    object_type: str,
    expected_rule: str,
    pool: Callable[[Network], list[str]],
    candidates: Callable[[Network], list[str]] | None = None,
) -> Callable[[Applier], Applier]:
    """Register an error type. Registry order is the (deterministic) execution order."""

    def decorator(func: Applier) -> Applier:
        if name in REGISTRY:
            raise ValueError(f"Error type '{name}' registered twice")
        REGISTRY[name] = ErrorType(name, object_type, expected_rule, pool, candidates or pool, func)
        return func

    return decorator


def _all_nodes(net: Network) -> list[str]:
    return sorted(net.nodes.index)


def _junctions(net: Network) -> list[str]:
    return sorted(net.nodes.index[net.nodes.node_type == "JUNCTION"])


def _all_pipes(net: Network) -> list[str]:
    return sorted(net.pipes.index)


def _long_pipes(net: Network) -> list[str]:
    return sorted(net.pipes.index[net.pipes.length_m >= GAP_MIN_PIPE_LENGTH])


def _wkt(geom) -> str:
    return shapely.to_wkt(geom, rounding_precision=COORD_DECIMALS, trim=True)


def _offset(rng: np.random.Generator, low: float, high: float) -> tuple[float, float, float]:
    """Random (dx, dy) of length in [low, high], rounded to mm, and its exact length."""
    while True:
        dist = rng.uniform(low, high)
        angle = rng.uniform(0.0, 2.0 * math.pi)
        dx = round(dist * math.cos(angle), COORD_DECIMALS)
        dy = round(dist * math.sin(angle), COORD_DECIMALS)
        actual = math.hypot(dx, dy)
        if low <= actual <= high:  # rounding to mm must not leave the range
            return dx, dy, actual


@register("duplicate_node", "node", "V09", pool=_all_nodes, candidates=_junctions)
def duplicate_node(net: Network, node_id: str, rng: np.random.Generator) -> tuple[str, dict]:
    """Copy of a junction under a new ID, shifted by less than 0.1 m."""
    row = net.nodes.loc[node_id]
    x, y = shapely.from_wkt(row.geom_wkt).coords[0]
    dx, dy, dist = _offset(rng, *DUPLICATE_NODE_SHIFT)
    new_id = f"{node_id}_dup"
    while new_id in net.nodes.index or any(n["node_id"] == new_id for n in net.extra_nodes):
        new_id += "x"
    copy = {"node_id": new_id, **row.to_dict()}
    copy["geom_wkt"] = _wkt(Point(x + dx, y + dy))
    net.extra_nodes.append(copy)
    return new_id, {"duplicate_of": node_id, "shift_m": round(dist, 3)}


@register("duplicate_record", "edge", "V01", pool=_all_pipes)
def duplicate_record(net: Network, edge_id: str, rng: np.random.Generator) -> tuple[str, dict]:
    """The same pipe row repeated with the same ID."""
    net.extra_edges.append({"edge_id": edge_id, **net.edges.loc[edge_id].to_dict()})
    return edge_id, {"copies": 2}


@register("geometry_gap", "edge", "V07", pool=_all_pipes, candidates=_long_pipes)
def geometry_gap(net: Network, edge_id: str, rng: np.random.Generator) -> tuple[str, dict]:
    """One endpoint of a pipe moved 0.6-5 m away from its node."""
    coords = list(shapely.from_wkt(net.edges.at[edge_id, "geom_wkt"]).coords)
    end = "start" if rng.random() < 0.5 else "end"
    i = 0 if end == "start" else -1
    dx, dy, dist = _offset(rng, *GAP_SHIFT)
    coords[i] = (coords[i][0] + dx, coords[i][1] + dy)
    net.edges.at[edge_id, "geom_wkt"] = _wkt(LineString(coords))
    return edge_id, {"endpoint": end, "shift_m": round(dist, 3)}


@register("length_mismatch", "edge", "V08", pool=_all_pipes)
def length_mismatch(net: Network, edge_id: str, rng: np.random.Generator) -> tuple[str, dict]:
    """`length_m` multiplied by 0.5 or 3."""
    factor = float(rng.choice(LENGTH_FACTORS))
    original = float(net.edges.at[edge_id, "length_m"])
    net.edges.at[edge_id, "length_m"] = round(original * factor, COORD_DECIMALS)
    return edge_id, {"factor": factor, "original_length_m": original}


@register("self_loop", "edge", "V11", pool=_all_pipes)
def self_loop(net: Network, edge_id: str, rng: np.random.Generator) -> tuple[str, dict]:
    """`to_node` set to `from_node`; geometry is left unchanged."""
    original = net.edges.at[edge_id, "to_node"]
    net.edges.at[edge_id, "to_node"] = net.edges.at[edge_id, "from_node"]
    return edge_id, {"original_to_node": original}


@dataclass(frozen=True)
class InjectResult:
    network: str
    seed: int
    out_dir: Path
    nodes: pd.DataFrame
    edges: pd.DataFrame
    ground_truth: pd.DataFrame


def parse_types(types: str | list[str] | None) -> list[str]:
    """Validate requested error types; None means all, in registry order."""
    if types is None:
        return list(REGISTRY)
    names = [t.strip() for t in types.split(",")] if isinstance(types, str) else list(types)
    names = [t for t in names if t]
    unknown = sorted(set(names) - set(REGISTRY))
    if unknown or not names:
        known = ", ".join(REGISTRY)
        raise InjectError(
            f"Unknown error type(s): {', '.join(unknown) or '(none)'}. Known: {known}"
        )
    return [t for t in REGISTRY if t in names]  # registry order, duplicates removed


def network_name(network: str) -> str:
    """Name under which `hdised extract` stored a network: the file stem for `.inp` paths."""
    return Path(network).stem if network.lower().endswith(".inp") else network


def read_network(network: str, raw_dir: Path = Path("data/raw")) -> tuple[pd.DataFrame, ...]:
    """Read the clean extracted network; fail with a hint when it is missing."""
    base = Path(raw_dir) / network_name(network)
    paths = (base / "nodes.csv", base / "edges.csv")
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise InjectError(
            f"Missing {', '.join(missing)}. Run `hdised extract --network {network}` first."
        )
    # Only empty fields are missing values: IDs such as "NA" or "null" stay literal strings.
    return tuple(
        pd.read_csv(p, dtype=ID_DTYPES, keep_default_na=False, na_values=[""]) for p in paths
    )


def inject_frames(
    nodes: pd.DataFrame,
    edges: pd.DataFrame,
    seed: int,
    rate: float,
    types: list[str] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Apply error types to copies of `nodes` and `edges`; return them with ground truth."""
    if seed < 0:
        raise InjectError(f"--seed must be a non-negative integer, got {seed}")
    if not 0 < rate <= 1:
        raise InjectError(f"--rate must be in (0, 1], got {rate}")
    selected = parse_types(types)
    net = Network(nodes.set_index("node_id", drop=True), edges.set_index("edge_id", drop=True))
    rng = np.random.default_rng(seed)
    truth: list[dict] = []

    for name in selected:
        et = REGISTRY[name]
        wanted = max(1, round(rate * len(et.pool(net))))
        free = [i for i in et.candidates(net) if (et.object_type, i) not in net.used]
        if len(free) < wanted:
            log.warning("%s: only %d of %d requested objects available", name, len(free), wanted)
        chosen = sorted(rng.choice(free, size=min(wanted, len(free)), replace=False).tolist())
        for obj_id in chosen:
            net.used.add((et.object_type, obj_id))
            affected, details = et.apply(net, obj_id, rng)
            truth.append(
                {
                    "object_type": et.object_type,
                    "object_id": affected,
                    "error_type": name,
                    "expected_rule": et.expected_rule,
                    "details": json.dumps(details, sort_keys=True),
                }
            )

    out_nodes = pd.concat(
        [net.nodes.reset_index(), pd.DataFrame(net.extra_nodes, columns=nodes.columns)],
        ignore_index=True,
    )[list(nodes.columns)]
    out_edges = pd.concat(
        [net.edges.reset_index(), pd.DataFrame(net.extra_edges, columns=edges.columns)],
        ignore_index=True,
    )[list(edges.columns)]
    ground_truth = pd.DataFrame(truth, columns=list(GROUND_TRUTH_COLUMNS))
    return out_nodes, out_edges, ground_truth


def inject(
    network: str = "Net3",
    seed: int = 42,
    rate: float = 0.05,
    types: str | list[str] | None = None,
    raw_dir: Path = Path("data/raw"),
    out_root: Path = Path("data/injected"),
) -> InjectResult:
    """Inject errors into `<raw_dir>/<network>` and write `<out_root>/<network>/<seed>/`."""
    name = network_name(network)
    nodes, edges = read_network(name, raw_dir)
    selected = parse_types(types)
    out_nodes, out_edges, truth = inject_frames(nodes, edges, seed, rate, selected)

    out_dir = Path(out_root) / name / str(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv = {"index": False, "float_format": "%.6f", "lineterminator": "\n"}
    out_nodes.to_csv(out_dir / "nodes.csv", **csv)
    out_edges.to_csv(out_dir / "edges.csv", **csv)
    truth.to_csv(out_dir / "ground_truth.csv", **csv)
    params = {
        "network": name,
        "seed": seed,
        "rate": rate,
        "types": selected,
        "counts": {t: int((truth.error_type == t).sum()) for t in selected},
        "source": str(Path(raw_dir) / name),
    }
    (out_dir / "params.json").write_text(json.dumps(params, indent=2) + "\n", encoding="utf-8")
    log.info("Injected %d errors into %s (seed %d) -> %s", len(truth), name, seed, out_dir)
    return InjectResult(name, seed, out_dir, out_nodes, out_edges, truth)
