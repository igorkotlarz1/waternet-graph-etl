// Q7: Failure isolation
// Proves: a burst pipe can be isolated; the segment reachable from it through pipes only (no valve or pump), the valves to close and pumps to stop on its boundary, and the demand cut off.
// Default pipe: the pipe next to a valve whose segment has the most boundary valves; without valves, the first pipe (then nothing can be isolated).
// @param pipe_id = CALL () { MATCH ()-[:VALVE]->(n)-[p:PIPE]-() WITH DISTINCT n, p CALL apoc.path.subgraphNodes(n, {relationshipFilter: 'PIPE', minLevel: 0}) YIELD node WITH p, collect(node) AS segment CALL (segment) { UNWIND segment AS s MATCH (s)-[r:VALVE]-(o) WHERE NOT o IN segment RETURN count(DISTINCT r) AS valves } RETURN p.id AS id, valves, size(segment) AS nodes UNION ALL MATCH ()-[p:PIPE]->() WITH p ORDER BY p.id LIMIT 1 RETURN p.id AS id, -1 AS valves, 0 AS nodes } RETURN id ORDER BY valves DESC, nodes, id LIMIT 1
MATCH (a:Node)-[failed:PIPE {id: $pipe_id}]->(:Node)
CALL apoc.path.subgraphNodes(a, {relationshipFilter: 'PIPE', minLevel: 0}) YIELD node
WITH failed, collect(node) AS segment
CALL (segment) {
  UNWIND segment AS s
  OPTIONAL MATCH (s)-[r:VALVE|PUMP]-(o)
  WHERE NOT o IN segment
  RETURN [id IN collect(DISTINCT CASE WHEN type(r) = 'VALVE' THEN r.id END) WHERE id IS NOT NULL] AS valves,
         [id IN collect(DISTINCT CASE WHEN type(r) = 'PUMP' THEN r.id END) WHERE id IS NOT NULL] AS pumps
}
RETURN failed.id AS pipe, size(segment) AS segment_nodes,
       apoc.coll.sort(valves) AS valves_to_close, apoc.coll.sort(pumps) AS pumps_to_stop,
       round(reduce(q = 0.0, s IN segment | q + coalesce(s.base_demand_lps, 0.0)), 3) AS cut_demand_lps,
       any(s IN segment WHERE s:Tank OR s:Reservoir) AS segment_has_source
