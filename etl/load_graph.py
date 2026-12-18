"""Load the `marts` schema into Neo4j and reconcile the graph against PostGIS (Session 11).

Graph model (CLAUDE.md invariant 2): every node is `:Node` plus one of `:Junction`,
`:Tank`, `:Reservoir`; pipes, pumps and valves are relationships `:PIPE`, `:PUMP`,
`:VALVE` from `from_node` to `to_node`.

The load is idempotent (invariant 6):

1. uniqueness constraints on `Node.id` and on the `id` of each relationship type;
2. in one transaction: every relationship not in marts as (type, id, ends) for this run
   is deleted (the Neo4j database holds only the network graph);
3. nodes are written with `MERGE (n:Node {id})` in batches; the type label is set and
   the other type labels removed;
4. relationships are written with `MERGE (a)-[r:TYPE {id}]->(b)` in batches;
5. every node that is not a `:Node` of this run in marts is deleted (`DETACH DELETE`);
6. reconciliation compares Neo4j with `marts`: counts per label and relationship type and
   in total, length per relationship type and the number of connected components. A
   mismatch rolls the transaction back, so Neo4j keeps the previous graph.

Only `marts` is read (invariant 3); PostGIS is never changed. The loader uses plain
Cypher, without APOC or GDS.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from etl.config import Settings

NODE_LABELS = ("Junction", "Tank", "Reservoir")
EDGE_TYPES = ("PIPE", "PUMP", "VALVE")
BATCH_SIZE = 1000
LENGTH_TOLERANCE_M = 0.001
# Neo4j cartesian CRS: the coordinates are EPSG:2180 metres (invariant 8).
CARTESIAN_SRID = 7203

NODES_SQL = """
select node_id, label, node_type, elevation_m, base_demand_lps, x, y,
       coalesce(has_warning, false), coalesce(warning_rules, '{}'::text[])
from marts.graph_nodes
order by node_id
"""
EDGES_SQL = """
select edge_id, edge_type, from_node, to_node, length_m, diameter_mm, roughness,
       status, valve_type, coalesce(has_warning, false),
       coalesce(warning_rules, '{}'::text[]), geom_wkt
from marts.graph_edges
order by edge_id
"""
RUN_SQL = """
select min(run_id), count(distinct run_id)
from (select run_id from marts.graph_nodes
      union all
      select run_id from marts.graph_edges) as r
"""


class LoadGraphError(RuntimeError):
    """The graph cannot be loaded (empty or inconsistent marts, unexpected run)."""


class ReconciliationError(LoadGraphError):
    """Neo4j does not match `marts` after the load."""

    def __init__(self, reconciliation: Reconciliation) -> None:
        failed = ", ".join(c.name for c in reconciliation.checks if not c.ok)
        super().__init__(f"Reconciliation failed: {failed}")
        self.reconciliation = reconciliation


@dataclass(frozen=True)
class Check:
    """One reconciliation check: the value in PostGIS (`marts`) and in Neo4j."""

    name: str
    postgis: float
    neo4j: float
    tolerance: float = 0.0

    @property
    def ok(self) -> bool:
        return abs(self.postgis - self.neo4j) <= self.tolerance


@dataclass
class Reconciliation:
    run_id: int
    checks: list[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)


@dataclass
class LoadResult:
    run_id: int
    network: str
    nodes: dict[str, int]
    edges: dict[str, int]
    deleted_nodes: int
    deleted_edges: int
    reconciliation: Reconciliation


@dataclass(frozen=True)
class MartsGraph:
    """The `marts` graph of one run, as plain Python rows ready for Cypher."""

    run_id: int
    network: str
    nodes: list[dict]
    edges: list[dict]


# --- reading marts -------------------------------------------------------------------


def read_marts(settings: Settings, expected_run: int | None = None) -> MartsGraph:
    """Read `marts.graph_nodes` / `marts.graph_edges` (the run built by the last transform)."""
    import psycopg

    with psycopg.connect(settings.pg_conninfo) as conn:
        try:
            run_id, n_runs = conn.execute(RUN_SQL).fetchone()
        except psycopg.errors.UndefinedTable as exc:
            raise LoadGraphError("marts does not exist: run `hdised transform` first.") from exc
        if run_id is None:
            raise LoadGraphError("marts is empty: run `hdised transform` first.")
        if n_runs > 1:
            raise LoadGraphError("marts holds more than one run; rebuild it with `transform`.")
        run_id = int(run_id)
        if expected_run is not None and expected_run != run_id:
            raise LoadGraphError(
                f"marts holds run {run_id}, not run {expected_run}: "
                f"run `hdised transform --run-id {expected_run}` first."
            )
        row = conn.execute("select network from raw.runs where run_id = %s", (run_id,)).fetchone()
        network = row[0] if row else "?"
        node_rows = conn.execute(NODES_SQL).fetchall()
        edge_rows = conn.execute(EDGES_SQL).fetchall()

    nodes = [
        {
            "id": r[0],
            "label": r[1],
            "props": {
                "id": r[0],
                "node_type": r[2],
                "elevation_m": r[3],
                "base_demand_lps": r[4],
                "x": r[5],
                "y": r[6],
                "has_warning": r[7],
                "warning_rules": list(r[8]),
                "run_id": run_id,
                "network": network,
            },
        }
        for r in node_rows
    ]
    unknown = {n["label"] for n in nodes} - set(NODE_LABELS)
    if unknown:
        raise LoadGraphError(f"Unknown node label(s) in marts: {sorted(unknown)}")
    edges = [
        {
            "id": r[0],
            "type": r[1],
            "from": r[2],
            "to": r[3],
            "props": {
                "id": r[0],
                "length_m": r[4],
                "diameter_mm": r[5],
                "roughness": r[6],
                "status": r[7],
                "valve_type": r[8],
                "has_warning": r[9],
                "warning_rules": list(r[10]),
                "geom_wkt": r[11],
                "run_id": run_id,
                "network": network,
            },
        }
        for r in edge_rows
    ]
    unknown = {e["type"] for e in edges} - set(EDGE_TYPES)
    if unknown:
        raise LoadGraphError(f"Unknown edge type(s) in marts: {sorted(unknown)}")
    node_ids = {n["id"] for n in nodes}
    dangling = sorted(
        e["id"] for e in edges if e["from"] not in node_ids or e["to"] not in node_ids
    )
    if dangling:
        raise LoadGraphError(f"marts edges without an end node: {dangling[:10]}")
    return MartsGraph(run_id, network, nodes, edges)


# --- Neo4j ---------------------------------------------------------------------------


def _driver(settings: Settings):
    from neo4j import GraphDatabase

    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    return GraphDatabase.driver(settings.neo4j_uri, auth=auth)


def _edge_key(rel: str, edge_id: str, from_node: str, to_node: str) -> str:
    return f"{rel}|{edge_id}|{from_node}|{to_node}"


def _batches(rows: list[dict], size: int) -> Iterator[list[dict]]:
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def ensure_constraints(session) -> None:
    session.run(
        "CREATE CONSTRAINT node_id_unique IF NOT EXISTS FOR (n:Node) REQUIRE n.id IS UNIQUE"
    ).consume()
    for rel in EDGE_TYPES:
        session.run(
            f"CREATE CONSTRAINT {rel.lower()}_id_unique IF NOT EXISTS "
            f"FOR ()-[r:{rel}]-() REQUIRE r.id IS UNIQUE"
        ).consume()


def _write_nodes(tx, nodes: list[dict], batch_size: int) -> dict[str, int]:
    written: dict[str, int] = {}
    for label in NODE_LABELS:
        rows = [n for n in nodes if n["label"] == label]
        others = ":".join(lbl for lbl in NODE_LABELS if lbl != label)
        query = (
            "UNWIND $rows AS row "
            "MERGE (n:Node {id: row.id}) "
            "SET n += row.props, "
            "    n.location = point({x: row.props.x, y: row.props.y, srid: $srid}), "
            f"    n:{label} "
            f"REMOVE n:{others}"
        )
        for batch in _batches(rows, batch_size):
            tx.run(query, rows=batch, srid=CARTESIAN_SRID).consume()
        written[label] = len(rows)
    return written


def _write_edges(tx, edges: list[dict], batch_size: int) -> dict[str, int]:
    written: dict[str, int] = {}
    for rel in EDGE_TYPES:
        rows = [e for e in edges if e["type"] == rel]
        query = (
            "UNWIND $rows AS row "
            "MATCH (a:Node {id: row.from}), (b:Node {id: row.to}) "
            f"MERGE (a)-[r:{rel} {{id: row.id}}]->(b) "
            "SET r += row.props"
        )
        for batch in _batches(rows, batch_size):
            tx.run(query, rows=batch).consume()
        written[rel] = len(rows)
    return written


def _delete_stale_edges(tx, run_id: int, edges: list[dict]) -> int:
    """Delete every relationship that is not in marts as (type, id, from, to) for this run.

    The Neo4j database holds only the network graph, so relationships of any other type
    or run, and relationships without an id, are removed as well.
    """
    wanted = [_edge_key(e["type"], e["id"], e["from"], e["to"]) for e in edges]
    return tx.run(
        "MATCH (a)-[r]->(b) "
        "WHERE r.run_id IS NULL OR r.run_id <> $run "
        "   OR r.id IS NULL OR a.id IS NULL OR b.id IS NULL "
        "   OR NOT type(r) + '|' + r.id + '|' + a.id + '|' + b.id IN $wanted "
        "DELETE r RETURN count(r) AS n",
        run=run_id,
        wanted=wanted,
    ).single()["n"]


def _delete_stale_nodes(tx, run_id: int, nodes: list[dict]) -> int:
    """Delete every node that is not a `:Node` of this run listed in marts."""
    return tx.run(
        "MATCH (n) "
        "WHERE NOT n:Node OR n.run_id IS NULL OR n.run_id <> $run "
        "   OR n.id IS NULL OR NOT n.id IN $ids "
        "DETACH DELETE n RETURN count(n) AS n",
        run=run_id,
        ids=[n["id"] for n in nodes],
    ).single()["n"]


# --- reconciliation ------------------------------------------------------------------


def count_components(node_ids: Iterable[str], edges: Iterable[tuple[str, str]]) -> int:
    """Number of weakly connected components (union-find), isolated nodes included."""
    parent: dict[str, str] = {n: n for n in node_ids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in edges:
        parent.setdefault(a, a)
        parent.setdefault(b, b)
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    return len({find(n) for n in parent})


def _graph_from_neo4j(tx) -> tuple[dict, dict, dict, list[str], list[tuple[str, str]]]:
    labels = {
        label: tx.run(f"MATCH (n:Node:{label}) RETURN count(n) AS n").single()["n"]
        for label in NODE_LABELS
    }
    counts: dict[str, int] = {}
    lengths: dict[str, float] = {}
    for rel in EDGE_TYPES:
        rec = tx.run(
            f"MATCH ()-[r:{rel}]->() RETURN count(r) AS n, sum(coalesce(r.length_m, 0.0)) AS s"
        ).single()
        counts[rel], lengths[rel] = rec["n"], float(rec["s"])
    # whole database: anything that is not in marts must show up here
    node_ids = [r["id"] for r in tx.run("MATCH (n) RETURN elementId(n) AS id")]
    pairs = [
        (r["a"], r["b"])
        for r in tx.run("MATCH (a)-[r]->(b) RETURN elementId(a) AS a, elementId(b) AS b")
    ]
    return labels, counts, lengths, node_ids, pairs


def _reconcile(tx, marts: MartsGraph) -> Reconciliation:
    labels, counts, lengths, node_ids, pairs = _graph_from_neo4j(tx)
    rec = Reconciliation(run_id=marts.run_id)
    for label in NODE_LABELS:
        expected = sum(1 for n in marts.nodes if n["label"] == label)
        rec.checks.append(Check(f"nodes :{label}", expected, labels[label]))
    rec.checks.append(Check("nodes (total)", len(marts.nodes), len(node_ids)))
    for rel in EDGE_TYPES:
        rows = [e for e in marts.edges if e["type"] == rel]
        rec.checks.append(Check(f"relationships :{rel}", len(rows), counts[rel]))
        total = sum(e["props"]["length_m"] or 0.0 for e in rows)
        rec.checks.append(Check(f"length_m sum :{rel}", total, lengths[rel], LENGTH_TOLERANCE_M))
    rec.checks.append(Check("relationships (total)", len(marts.edges), len(pairs)))
    pg_components = count_components(
        (n["id"] for n in marts.nodes), ((e["from"], e["to"]) for e in marts.edges)
    )
    rec.checks.append(
        Check("connected components", pg_components, count_components(node_ids, pairs))
    )
    return rec


def reconcile(settings: Settings, marts: MartsGraph | None = None) -> Reconciliation:
    """Compare the current Neo4j graph with `marts` (no changes to either side)."""
    marts = marts or read_marts(settings)
    with _driver(settings) as driver, driver.session() as session:
        return session.execute_read(_reconcile, marts)


# --- entry point ---------------------------------------------------------------------


def load_graph(
    settings: Settings, expected_run: int | None = None, batch_size: int = BATCH_SIZE
) -> LoadResult:
    """Load `marts` into Neo4j (idempotent) and reconcile; raise on any mismatch.

    The data changes and the reconciliation run in one transaction: a failed batch or a
    reconciliation mismatch rolls back, and Neo4j keeps the previous graph.
    """
    from neo4j.exceptions import ClientError

    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    marts = read_marts(settings, expected_run)
    with _driver(settings) as driver:
        driver.verify_connectivity()
        with driver.session() as session:
            try:
                ensure_constraints(session)
            except ClientError as exc:
                raise LoadGraphError(
                    f"Cannot create the uniqueness constraints ({exc.message}). The graph "
                    "holds duplicate ids from a load without constraints: clear it with "
                    "`MATCH (n) DETACH DELETE n` and run `hdised load-graph` again."
                ) from exc
            with session.begin_transaction() as tx:
                deleted_edges = _delete_stale_edges(tx, marts.run_id, marts.edges)
                nodes = _write_nodes(tx, marts.nodes, batch_size)
                edges = _write_edges(tx, marts.edges, batch_size)
                deleted_nodes = _delete_stale_nodes(tx, marts.run_id, marts.nodes)
                reconciliation = _reconcile(tx, marts)
                if not reconciliation.ok:
                    tx.rollback()
                    raise ReconciliationError(reconciliation)
                tx.commit()
    return LoadResult(
        run_id=marts.run_id,
        network=marts.network,
        nodes=nodes,
        edges=edges,
        deleted_nodes=deleted_nodes,
        deleted_edges=deleted_edges,
        reconciliation=reconciliation,
    )
