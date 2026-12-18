{{ config(severity='warn', tags=['validation', 'geometry'], meta={'rule_id': 'V10', 'severity': 'WARNING'}) }}
-- V10: two pipes with different IDs join the same pair of nodes (in either direction) and
-- follow nearly the same line. The pipe with the smaller ID is kept; the other is reported.
-- Rows that repeat the same edge_id are V01.
with pipes as (
    select distinct on (edge_id)
        edge_id,
        least(from_node, to_node) as node_a,
        greatest(from_node, to_node) as node_b,
        geom
    from {{ ref('stg_edges') }}
    where edge_type = 'PIPE'
      and from_node is not null and to_node is not null
      and geom is not null and geometrytype(geom) = 'LINESTRING'
    order by edge_id, line_no
)

select
    'edge' as object_type,
    dup.edge_id as object_id,
    jsonb_build_object(
        'kept_edge', min(kept.edge_id),
        'node_a', dup.node_a,
        'node_b', dup.node_b,
        'hausdorff_m', round(min(st_hausdorffdistance(kept.geom, dup.geom))::numeric, 3)
    ) as details,
    dup.geom
from pipes as dup
join pipes as kept
  on kept.node_a = dup.node_a
 and kept.node_b = dup.node_b
 and kept.edge_id < dup.edge_id
 and st_hausdorffdistance(kept.geom, dup.geom) < {{ var('v10_hausdorff_m') }}
group by dup.edge_id, dup.node_a, dup.node_b, dup.geom
