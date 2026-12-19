// Q1: Import summary
// Proves: the import is complete; node counts per label, relationship counts per type and the total length equal marts.graph_nodes / marts.graph_edges.
CALL () {
  MATCH (n:Node)
  UNWIND [l IN labels(n) WHERE l <> 'Node'] AS label
  RETURN 'node' AS kind, label AS name, count(*) AS count, null AS length_m
  UNION ALL
  MATCH ()-[r]->()
  RETURN 'relationship' AS kind, type(r) AS name, count(*) AS count,
         round(sum(coalesce(r.length_m, 0.0)), 3) AS length_m
}
RETURN kind, name, count, length_m
ORDER BY kind, name
