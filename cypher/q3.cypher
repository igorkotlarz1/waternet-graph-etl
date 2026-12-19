// Q3: Neighbourhood of a node
// Proves: relationships connect the right nodes; the neighbours within two hops of a node, with the path of pipes, pumps and valves to each.
// @param node_id = MATCH (n:Node) RETURN n.id ORDER BY COUNT { (n)--() } DESC, n.id LIMIT 1
MATCH path = (start:Node {id: $node_id})-[*1..2]-(other:Node)
WHERE other <> start
WITH other, path
ORDER BY length(path), [r IN relationships(path) | r.id]
WITH other, head(collect(path)) AS shortest
WITH other, length(shortest) AS hops,
     [r IN relationships(shortest) | type(r) + ' ' + r.id] AS via
RETURN other.id AS neighbour, [l IN labels(other) WHERE l <> 'Node'][0] AS label, hops, via
ORDER BY hops, neighbour
