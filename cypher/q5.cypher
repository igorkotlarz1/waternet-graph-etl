// Q5: Shortest supply path (Dijkstra)
// Proves: water can reach the consumer with the highest demand from a source; the shortest path from the nearest tank or reservoir, in metres of pipe.
// @param consumer_id = MATCH (j:Junction) WHERE j.base_demand_lps IS NOT NULL RETURN j.id ORDER BY j.base_demand_lps DESC, j.id LIMIT 1
MATCH (consumer:Node {id: $consumer_id})
MATCH (source:Node) WHERE source:Tank OR source:Reservoir
CALL gds.shortestPath.dijkstra.stream('network', {
  sourceNode: source, targetNode: consumer, relationshipWeightProperty: 'length_m'
})
YIELD totalCost, nodeIds
WITH source, consumer, totalCost, nodeIds
ORDER BY totalCost, source.id
LIMIT 1
RETURN source.id AS source, consumer.id AS consumer, round(totalCost, 1) AS length_m,
       size(nodeIds) - 1 AS hops,
       [id IN nodeIds | gds.util.asNode(id).id] AS path
