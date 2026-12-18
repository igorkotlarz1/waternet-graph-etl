{#- Distances between each edge's end points and its from/to nodes (V07). Edges whose nodes
    are missing (V05) or whose geometry is not a usable LINESTRING (V06) are left out. A node
    ID that occurs twice (V01) is matched once. -#}
{% macro endpoint_gaps() %}
with nodes as (
    select distinct on (node_id) node_id, geom
    from {{ ref('stg_nodes') }}
    where geom is not null and geometrytype(geom) = 'POINT' and not st_isempty(geom)
    order by node_id, line_no
),

edges as (
    select edge_id, from_node, to_node, geom
    from {{ ref('stg_edges') }}
    where geom is not null and geometrytype(geom) = 'LINESTRING' and not st_isempty(geom)
)

select
    e.edge_id,
    e.from_node,
    e.to_node,
    e.geom,
    st_distance(st_startpoint(e.geom), f.geom) as start_gap_m,
    st_distance(st_endpoint(e.geom), t.geom) as end_gap_m
from edges as e
join nodes as f on f.node_id = e.from_node
join nodes as t on t.node_id = e.to_node
{% endmacro %}
