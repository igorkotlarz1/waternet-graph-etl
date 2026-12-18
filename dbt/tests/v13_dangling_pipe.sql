{{ config(severity='warn', tags=['validation', 'topology'], meta={'rule_id': 'V13', 'severity': 'WARNING'}) }}
-- V13: an edge end at a degree-1 node that lies within the tolerance of another edge not
-- connected to that node: the pipe stops just short of the network instead of joining it.
-- Real dead ends (degree 1, far from other pipes) are not reported.
with edges as (
    select edge_id, from_node, to_node, geom
    from {{ ref('stg_edges') }}
    where geom is not null and geometrytype(geom) = 'LINESTRING'
),

ends as (
    select edge_id, 'start' as end_name, from_node as node_id, st_startpoint(geom) as pt, geom
    from edges
    union all
    select edge_id, 'end', to_node, st_endpoint(geom), geom
    from edges
),

loose as (
    select e.*
    from ends as e
    join {{ ref('int_components') }} as c on c.node_id = e.node_id
    where c.degree = 1
),

near as (
    select
        l.edge_id,
        l.end_name,
        l.node_id,
        l.geom,
        o.edge_id as near_edge,
        st_distance(l.pt, o.geom) as distance_m,
        row_number() over (
            partition by l.edge_id, l.end_name order by st_distance(l.pt, o.geom), o.edge_id
        ) as rn
    from loose as l
    join edges as o
      on o.edge_id <> l.edge_id
     and l.node_id is distinct from o.from_node
     and l.node_id is distinct from o.to_node
     and st_dwithin(o.geom, l.pt, {{ var('v13_tolerance_m') }})
)

select
    'edge' as object_type,
    edge_id as object_id,
    jsonb_agg(jsonb_build_object(
        'end', end_name, 'node', node_id, 'near_edge', near_edge,
        'distance_m', round(distance_m::numeric, 3)
    ) order by end_name) as details,
    geom
from near
where rn = 1
group by edge_id, geom
