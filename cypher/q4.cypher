// Q4: GDS projection `network`
// Proves: the graph can be analysed with GDS; an undirected in-memory projection of all nodes and relationships, weighted by length_m (0 for pumps and valves, which have no length).
CALL gds.graph.drop('network', false) YIELD graphName
RETURN graphName;
CALL gds.graph.project(
  'network',
  'Node',
  {
    PIPE:  {orientation: 'UNDIRECTED', properties: {length_m: {defaultValue: 0.0}}},
    PUMP:  {orientation: 'UNDIRECTED', properties: {length_m: {defaultValue: 0.0}}},
    VALVE: {orientation: 'UNDIRECTED', properties: {length_m: {defaultValue: 0.0}}}
  }
)
YIELD graphName, nodeCount, relationshipCount
RETURN graphName, nodeCount, relationshipCount
