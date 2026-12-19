// Q2: Isolated nodes
// Proves: every node of the graph has at least one pipe, pump or valve; an empty result means no isolated node passed validation (V12) and the quality gate.
MATCH (n:Node)
WHERE NOT (n)--()
RETURN n.id AS node_id, [l IN labels(n) WHERE l <> 'Node'][0] AS label, n.run_id AS run_id
ORDER BY node_id
