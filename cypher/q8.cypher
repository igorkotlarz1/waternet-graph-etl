// Q8: Critical nodes (betweenness centrality)
// Proves: the graph supports network analysis; the ten nodes that lie on the most shortest paths, whose failure would split or reroute the most supply.
CALL gds.betweenness.stream('network')
YIELD nodeId, score
WITH gds.util.asNode(nodeId) AS n, score
RETURN n.id AS node_id, [l IN labels(n) WHERE l <> 'Node'][0] AS label, round(score, 1) AS betweenness
ORDER BY betweenness DESC, node_id
LIMIT 10
