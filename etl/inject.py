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
- Optional synthetic isolation valves (`add_valves`) are part of the clean network, not
  errors: they are added first and have no ground-truth rows.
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
from shapely.ops import substring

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
DANGLING_SHORTEN = (0.2, 0.9)  # V13 looks for pipe ends within 1 m of another pipe
DANGLING_MIN_PIPE_LENGTH = 10.0
CROSSING_NODE_CLEARANCE = 1.0  # the added pipe passes no other node closer than this
UNKNOWN_EDGE_TYPE = "CONDUIT"
SOURCE_TYPES = frozenset({"RESERVOIR", "TANK"})

# Synthetic isolation valves (G8, query Q7).
VALVE_OFFSET = 3.0  # valve length; > 1 m so V13 does not see the shortened pipe as dangling
VALVE_MIN_PIPE_LENGTH = 20.0
VALVE_TYPE = "TCV"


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

    def node_ids(self) -> set[str]:
        return set(self.nodes.index) | {n["node_id"] for n in self.extra_nodes}

    def node_point(self, node_id: str) -> Point:
        if node_id in self.nodes.index:
            return shapely.from_wkt(self.nodes.at[node_id, "geom_wkt"])
        row = next(n for n in self.extra_nodes if n["node_id"] == node_id)
        return shapely.from_wkt(row["geom_wkt"])

    def sources(self) -> set[str]:
        found = set(self.nodes.index[self.nodes.node_type.isin(SOURCE_TYPES)])
        return found | {n["node_id"] for n in self.extra_nodes if n["node_type"] in SOURCE_TYPES}

    def unique_node_id(self, base: str) -> str:
        taken = self.node_ids()
        while base in taken:
            base += "x"
        return base

    def unique_edge_id(self, base: str) -> str:
        taken = set(self.edges.index) | {e["edge_id"] for e in self.extra_edges}
        while base in taken:
            base += "x"
        return base

    def adjacency(self) -> dict[str, list[tuple[str, str]]]:
        """node -> [(neighbour, edge_id)] over edges whose both ends exist (no self-loops)."""
        nodes = self.node_ids()
        adj: dict[str, list[tuple[str, str]]] = {n: [] for n in nodes}
        rows = list(zip(self.edges.index, self.edges.from_node, self.edges.to_node, strict=True))
        rows += [  # added edges; repeated records (same ID) do not change connectivity
            (e["edge_id"], e["from_node"], e["to_node"])
            for e in self.extra_edges
            if e["edge_id"] not in self.edges.index
        ]
        for eid, u, v in rows:
            if u in nodes and v in nodes and u != v:
                adj[u].append((v, eid))
                adj[v].append((u, eid))
        return adj


def component(adj: dict[str, list[tuple[str, str]]], start: str, skip_edge: str | None = None):
    """Nodes reachable from `start`, optionally ignoring one edge."""
    seen = {start}
    stack = [start]
    while stack:
        for nxt, eid in adj[stack.pop()]:
            if eid != skip_edge and nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def components(adj: dict[str, list[tuple[str, str]]]) -> list[set[str]]:
    """Connected components, as sets of node IDs."""
    left = set(adj)
    found = []
    while left:
        comp = component(adj, min(left))
        found.append(comp)
        left -= comp
    return found


def _bridge_sides(net: Network, adj, edge_id: str) -> tuple[set[str], set[str]] | None:
    """The two sides a pipe separates, or None when it is not a bridge."""
    u, v = net.edges.at[edge_id, "from_node"], net.edges.at[edge_id, "to_node"]
    if u not in adj or v not in adj or u == v:
        return None
    side_u = component(adj, u, edge_id)
    if v in side_u:
        return None
    return side_u, component(adj, v, edge_id)


Applier = Callable[[Network, str, np.random.Generator], tuple]


@dataclass(frozen=True)
class ErrorType:
    name: str
    object_type: str  # "node" | "edge"
    expected_rule: str
    pool: Callable[[Network], list[str]]  # objects the rate is computed from
    candidates: Callable[[Network], list[str]]  # objects this error may be applied to
    apply: Applier  # returns (affected object id, details[, rule when it varies per object])
    sequential: bool = False  # re-evaluate candidates after each change (graph-based types)


REGISTRY: dict[str, ErrorType] = {}


def register(
    name: str,
    object_type: str,
    expected_rule: str,
    pool: Callable[[Network], list[str]],
    candidates: Callable[[Network], list[str]] | None = None,
    sequential: bool = False,
) -> Callable[[Applier], Applier]:
    """Register an error type. Registry order is the (deterministic) execution order."""

    def decorator(func: Applier) -> Applier:
        if name in REGISTRY:
            raise ValueError(f"Error type '{name}' registered twice")
        REGISTRY[name] = ErrorType(
            name, object_type, expected_rule, pool, candidates or pool, func, sequential
        )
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


def _dangling_candidates(net: Network) -> list[str]:
    """Pipes long enough to shorten whose removal would not split the network."""
    adj = net.adjacency()
    pipes = net.pipes
    long = pipes.index[pipes.length_m >= DANGLING_MIN_PIPE_LENGTH]
    return sorted(e for e in long if _bridge_sides(net, adj, e) is None and _has_ends(net, e))


def _has_ends(net: Network, edge_id: str) -> bool:
    nodes = net.node_ids()
    row = net.edges.loc[edge_id]
    return row.from_node in nodes and row.to_node in nodes and row.from_node != row.to_node


@register(
    "dangling_pipe",
    "edge",
    "V13",
    pool=_all_pipes,
    candidates=_dangling_candidates,
    sequential=True,
)
def dangling_pipe(net: Network, edge_id: str, rng: np.random.Generator) -> tuple[str, dict]:
    """One end detached: the pipe now stops 0.2-0.9 m short of its node, at a new node."""
    line = shapely.from_wkt(net.edges.at[edge_id, "geom_wkt"])
    end = "start" if rng.random() < 0.5 else "end"
    col = "from_node" if end == "start" else "to_node"
    detached = net.edges.at[edge_id, col]
    short = round(float(rng.uniform(*DANGLING_SHORTEN)), COORD_DECIMALS)
    length = line.length
    new_line = (
        substring(line, short, length) if end == "start" else substring(line, 0, length - short)
    )
    tip = Point(new_line.coords[0] if end == "start" else new_line.coords[-1])
    tip = Point(round(tip.x, COORD_DECIMALS), round(tip.y, COORD_DECIMALS))
    coords = list(new_line.coords)
    coords[0 if end == "start" else -1] = tip.coords[0]
    new_line = LineString(coords)

    new_id = net.unique_node_id(f"{edge_id}_end")
    template = net.nodes.loc[detached] if detached in net.nodes.index else None
    net.extra_nodes.append(
        {
            "node_id": new_id,
            "node_type": "JUNCTION",
            "elevation_m": None if template is None else template.elevation_m,
            "base_demand_lps": 0.0,
            "geom_wkt": _wkt(tip),
        }
    )
    net.edges.at[edge_id, col] = new_id
    net.edges.at[edge_id, "geom_wkt"] = _wkt(new_line)
    net.edges.at[edge_id, "length_m"] = round(new_line.length, COORD_DECIMALS)
    return edge_id, {
        "endpoint": end,
        "detached_from": detached,
        "new_node": new_id,
        "gap_m": round(tip.distance(net.node_point(detached)), 3),
    }


def _fragment_candidates(net: Network) -> list[str]:
    """Bridges whose removal cuts off a fragment without a reservoir or tank."""
    adj = net.adjacency()
    sources = net.sources()
    found = []
    for edge_id in sorted(net.pipes.index):
        sides = _bridge_sides(net, adj, edge_id)
        if sides and any(not side & sources for side in sides):
            found.append(edge_id)
    return found


@register(
    "disconnected_fragment",
    "edge",
    "V15",
    pool=_all_pipes,
    candidates=_fragment_candidates,
    sequential=True,
)
def disconnected_fragment(net: Network, edge_id: str, rng: np.random.Generator) -> tuple[str, dict]:
    """A bridge pipe removed, so a fragment without a supply source falls off the network."""
    adj = net.adjacency()
    sides = _bridge_sides(net, adj, edge_id)
    sources = net.sources()
    cut_off = sorted(next(side for side in sides if not side & sources)) if sides else []
    row = net.edges.loc[edge_id]
    net.edges = net.edges.drop(index=edge_id)
    return edge_id, {
        "removed": True,
        "from_node": row.from_node,
        "to_node": row.to_node,
        "cut_off_nodes": cut_off,
    }


def _crossing_options(net: Network) -> dict[str, tuple[str, str, LineString]]:
    """For each pipe, the shortest new segment between two junctions that crosses it.

    The segment joins two junctions of the same component that are not linked yet, and
    keeps at least `CROSSING_NODE_CLEARANCE` from every other node, so it breaks V14
    without changing which nodes are connected.
    """
    junctions = _junctions(net)
    if len(junctions) < 2:
        return {}
    points = [net.node_point(j) for j in junctions]
    adj = net.adjacency()
    linked = {frozenset((u, v)) for u in adj for v, _ in adj[u]}
    label = {n: k for k, comp in enumerate(components(adj)) for n in comp}
    pairs, segments = [], []
    for i in range(len(junctions)):
        for j in range(i + 1, len(junctions)):
            a, b = junctions[i], junctions[j]
            # Same component only: the new pipe must not reconnect a cut-off fragment (V15).
            if label[a] == label[b] and frozenset((a, b)) not in linked:
                pairs.append((junctions[i], junctions[j]))
                segments.append(LineString([points[i], points[j]]))
    if not segments:
        return {}
    segments = np.array(segments, dtype=object)
    all_nodes = sorted(net.node_ids())
    node_tree = shapely.STRtree([net.node_point(n) for n in all_nodes])
    seg_idx, _ = node_tree.query(segments, predicate="dwithin", distance=CROSSING_NODE_CLEARANCE)
    near = np.bincount(seg_idx, minlength=len(segments))  # the two own endpoints count as 2
    clear = near == 2

    pipes = net.pipes
    pipe_ids = list(pipes.index)
    pipe_tree = shapely.STRtree(shapely.from_wkt(pipes.geom_wkt.to_numpy()))
    hit_seg, hit_pipe = pipe_tree.query(segments, predicate="crosses")
    best: dict[str, tuple[str, str, LineString]] = {}
    for s_i, p_i in zip(hit_seg.tolist(), hit_pipe.tolist(), strict=True):
        if not clear[s_i]:
            continue
        pid = pipe_ids[p_i]
        if pid not in best or segments[s_i].length < best[pid][2].length:
            best[pid] = (*pairs[s_i], segments[s_i])
    return best


def _crossing_candidates(net: Network) -> list[str]:
    return sorted(_crossing_options(net))


@register(
    "crossing_without_node",
    "edge",
    "V14",
    pool=_all_pipes,
    candidates=_crossing_candidates,
    sequential=True,
)
def crossing_without_node(net: Network, edge_id: str, rng: np.random.Generator) -> tuple[str, dict]:
    """A new pipe between two junctions that crosses `edge_id` without a shared node."""
    a, b, segment = _crossing_options(net)[edge_id]
    target = net.edges.loc[edge_id]
    new_id = net.unique_edge_id(f"X{edge_id}")
    length = round(segment.length, COORD_DECIMALS)
    net.extra_edges.append(
        {
            "edge_id": new_id,
            "edge_type": "PIPE",
            "from_node": a,
            "to_node": b,
            "length_m": length,
            "length_m_epanet": length,
            "diameter_mm": target.diameter_mm,
            "roughness": target.roughness,
            "status": "OPEN",
            "valve_type": None,
            "geom_wkt": _wkt(segment),
        }
    )
    return new_id, {"crosses": edge_id, "from_node": a, "to_node": b}


@register("invalid_attributes", "edge", "V02-V04", pool=_all_pipes)
def invalid_attributes(net: Network, edge_id: str, rng: np.random.Generator) -> tuple:
    """One invalid attribute: negative diameter (V04), unknown type (V03) or no `to_node` (V02)."""
    variant = int(rng.integers(3))
    if variant == 0:
        original = float(net.edges.at[edge_id, "diameter_mm"])
        net.edges.at[edge_id, "diameter_mm"] = -abs(original)
        return edge_id, {"field": "diameter_mm", "original": original}, "V04"
    if variant == 1:
        original = net.edges.at[edge_id, "edge_type"]
        net.edges.at[edge_id, "edge_type"] = UNKNOWN_EDGE_TYPE
        return edge_id, {"field": "edge_type", "original": original}, "V03"
    original = net.edges.at[edge_id, "to_node"]
    net.edges.at[edge_id, "to_node"] = None
    return edge_id, {"field": "to_node", "original": original}, "V02"


@register("broken_reference", "edge", "V05", pool=_all_pipes)
def broken_reference(net: Network, edge_id: str, rng: np.random.Generator) -> tuple[str, dict]:
    """`to_node` pointing at a node that does not exist; geometry is left unchanged."""
    original = net.edges.at[edge_id, "to_node"]
    missing = net.unique_node_id(f"{original}_missing")
    net.edges.at[edge_id, "to_node"] = missing
    return edge_id, {"original_to_node": original, "missing_node": missing}


def add_valves(
    nodes: pd.DataFrame, edges: pd.DataFrame, share: float, rng: np.random.Generator
) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """Insert isolation valves at the start of a share of pipes (at least one when share > 0).

    The pipe's first `VALVE_OFFSET` metres become a `VALVE` edge (`TCV`, OPEN) ending at a
    new junction, where the shortened pipe continues. Only pipes that start at a junction
    and are at least `VALVE_MIN_PIPE_LENGTH` long are used. Returns the new valve IDs.
    """
    if share <= 0:
        return nodes, edges, []
    node_idx = nodes.set_index("node_id")
    junctions = set(node_idx.index[node_idx.node_type == "JUNCTION"])
    pipes = edges[edges.edge_type == "PIPE"]
    pool = sorted(
        pipes.edge_id[(pipes.length_m >= VALVE_MIN_PIPE_LENGTH) & pipes.from_node.isin(junctions)]
    )
    wanted = min(len(pool), max(1, round(share * len(pipes))))
    if not pool:
        log.warning("add_valves: no pipe qualifies for a valve")
        return nodes, edges, []
    chosen = sorted(rng.choice(pool, size=wanted, replace=False).tolist())

    edges = edges.copy()
    taken_nodes = set(nodes.node_id)
    taken_edges = set(edges.edge_id)
    new_nodes, new_edges, valve_ids = [], [], []
    for pipe_id in chosen:
        i = edges.index[edges.edge_id == pipe_id][0]
        row = edges.loc[i]
        line = shapely.from_wkt(row.geom_wkt)
        head = list(substring(line, 0, VALVE_OFFSET).coords)  # keeps bends in the first 3 m
        split = (round(head[-1][0], COORD_DECIMALS), round(head[-1][1], COORD_DECIMALS))
        head[-1] = split
        junction = f"{pipe_id}_v"
        while junction in taken_nodes:
            junction += "x"
        valve = f"V{pipe_id}"
        while valve in taken_edges:
            valve += "x"
        taken_nodes.add(junction)
        taken_edges.add(valve)
        rest = list(substring(line, VALVE_OFFSET, line.length).coords)
        rest[0] = split
        rest_line = LineString(rest)
        new_nodes.append(
            {
                "node_id": junction,
                "node_type": "JUNCTION",
                "elevation_m": node_idx.at[row.from_node, "elevation_m"],
                "base_demand_lps": 0.0,
                "geom_wkt": _wkt(Point(split)),
            }
        )
        new_edges.append(
            {
                "edge_id": valve,
                "edge_type": "VALVE",
                "from_node": row.from_node,
                "to_node": junction,
                "length_m": None,
                "length_m_epanet": None,
                "diameter_mm": row.diameter_mm,
                "roughness": None,
                "status": "OPEN",
                "valve_type": VALVE_TYPE,
                "geom_wkt": _wkt(LineString(head)),
            }
        )
        edges.at[i, "from_node"] = junction
        edges.at[i, "geom_wkt"] = _wkt(rest_line)
        edges.at[i, "length_m"] = round(rest_line.length, COORD_DECIMALS)
        valve_ids.append(valve)
    nodes = pd.concat([nodes, pd.DataFrame(new_nodes, columns=nodes.columns)], ignore_index=True)
    edges = pd.concat([edges, pd.DataFrame(new_edges, columns=edges.columns)], ignore_index=True)
    return nodes, edges, valve_ids


@dataclass(frozen=True)
class InjectResult:
    network: str
    seed: int
    out_dir: Path
    nodes: pd.DataFrame
    edges: pd.DataFrame
    ground_truth: pd.DataFrame
    valves: list[str] = field(default_factory=list)


def parse_types(types: str | list[str] | None) -> list[str]:
    """Validate requested error types; None means all, "none" means no errors at all."""
    if types is None:
        return list(REGISTRY)
    if isinstance(types, list) and not types:
        return []  # an already parsed "none"
    names = [t.strip() for t in types.split(",")] if isinstance(types, str) else list(types)
    names = [t for t in names if t]
    if names == ["none"]:
        return []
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


def _pick(net: Network, et: ErrorType, wanted: int, rng: np.random.Generator):
    """Yield objects to corrupt. Types marked `sequential` re-evaluate their candidates after
    every change, because one change can alter which objects still qualify (e.g. bridges)."""
    rounds = wanted if et.sequential else 1
    per_round = 1 if et.sequential else wanted
    done = 0
    for _ in range(rounds):
        free = [i for i in et.candidates(net) if (et.object_type, i) not in net.used]
        chosen = sorted(rng.choice(free, size=min(per_round, len(free)), replace=False).tolist())
        for obj_id in chosen:
            done += 1
            yield obj_id
        if len(chosen) < per_round:
            break
    if done < wanted:
        log.warning("%s: only %d of %d requested objects available", et.name, done, wanted)


def _append(frame: pd.DataFrame, rows: list[dict], columns: list[str]) -> pd.DataFrame:
    """Append rows; with none, return the frame as is (an empty concat would make dtypes object
    and change how floats are written)."""
    if rows:
        frame = pd.concat([frame, pd.DataFrame(rows, columns=columns)], ignore_index=True)
    return frame[columns]


def inject_frames(
    nodes: pd.DataFrame,
    edges: pd.DataFrame,
    seed: int,
    rate: float,
    types: list[str] | None = None,
    valves: float = 0.0,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Apply error types to copies of `nodes` and `edges`; return them with ground truth.

    With `valves` > 0, synthetic isolation valves are added to that share of pipes first.
    """
    if seed < 0:
        raise InjectError(f"--seed must be a non-negative integer, got {seed}")
    if not 0 < rate <= 1:
        raise InjectError(f"--rate must be in (0, 1], got {rate}")
    if not 0 <= valves <= 1:
        raise InjectError(f"--add-valves must be in [0, 1], got {valves}")
    selected = parse_types(types)
    rng = np.random.default_rng(seed)
    columns = (list(nodes.columns), list(edges.columns))
    nodes, edges, _ = add_valves(nodes, edges, valves, rng)
    net = Network(nodes.set_index("node_id", drop=True), edges.set_index("edge_id", drop=True))
    truth: list[dict] = []

    # Pool sizes come from the clean network, before earlier types remove or retype pipes.
    pool_sizes = {name: len(REGISTRY[name].pool(net)) for name in selected}
    for name in selected:
        et = REGISTRY[name]
        wanted = max(1, round(rate * pool_sizes[name]))
        for obj_id in _pick(net, et, wanted, rng):
            net.used.add((et.object_type, obj_id))
            affected, details, *rule = et.apply(net, obj_id, rng)
            truth.append(
                {
                    "object_type": et.object_type,
                    "object_id": affected,
                    "error_type": name,
                    "expected_rule": rule[0] if rule else et.expected_rule,
                    "details": json.dumps(details, sort_keys=True),
                }
            )

    out_nodes = _append(net.nodes.reset_index(), net.extra_nodes, columns[0])
    out_edges = _append(net.edges.reset_index(), net.extra_edges, columns[1])
    ground_truth = pd.DataFrame(truth, columns=list(GROUND_TRUTH_COLUMNS))
    return out_nodes, out_edges, ground_truth


def inject(
    network: str = "Net3",
    seed: int = 42,
    rate: float = 0.05,
    types: str | list[str] | None = None,
    raw_dir: Path = Path("data/raw"),
    out_root: Path = Path("data/injected"),
    valves: float = 0.0,
) -> InjectResult:
    """Inject errors into `<raw_dir>/<network>` and write `<out_root>/<network>/<seed>/`."""
    name = network_name(network)
    nodes, edges = read_network(name, raw_dir)
    selected = parse_types(types)
    out_nodes, out_edges, truth = inject_frames(nodes, edges, seed, rate, selected, valves)
    old_valves = set(edges.edge_id[edges.edge_type == "VALVE"])
    valve_ids = [
        e for e in out_edges.edge_id[out_edges.edge_type == "VALVE"] if e not in old_valves
    ]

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
        "add_valves": valves,
        "valves": valve_ids,
        "source": str(Path(raw_dir) / name),
    }
    (out_dir / "params.json").write_text(json.dumps(params, indent=2) + "\n", encoding="utf-8")
    log.info("Injected %d errors into %s (seed %d) -> %s", len(truth), name, seed, out_dir)
    return InjectResult(name, seed, out_dir, out_nodes, out_edges, truth, valve_ids)
