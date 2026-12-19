// Q6: Connected components (WCC)
// Proves: the connectivity of the graph agrees with rule V15 in PostGIS; the number of weakly connected components and how many have no tank or reservoir (no supply).
CALL gds.wcc.stream('network')
YIELD nodeId, componentId
WITH componentId, collect(gds.util.asNode(nodeId)) AS members
WITH componentId, size(members) AS size,
     any(n IN members WHERE n:Tank OR n:Reservoir) AS has_source
RETURN count(*) AS components,
       sum(CASE WHEN has_source THEN 0 ELSE 1 END) AS components_without_source,
       max(size) AS largest_component,
       collect(CASE WHEN NOT has_source THEN size END) AS sizes_without_source
