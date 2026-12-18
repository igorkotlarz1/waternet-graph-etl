{{ config(severity='warn', tags=['validation', 'topology'], meta={'rule_id': 'V14', 'severity': 'WARNING'}) }}
-- V14: two edges cross in their interiors without a node. Both edges are reported, each with
-- the edges it crosses. Crossings listed in validation_exceptions (reviewed, e.g. pipes that
-- pass over each other) are left out.
with edges as (
    select distinct on (edge_id) edge_id, geom
    from {{ ref('stg_edges') }}
    where geom is not null and geometrytype(geom) = 'LINESTRING'
    order by edge_id, line_no
),

accepted as (
    select object_id, related_id
    from {{ ref('validation_exceptions') }}
    where rule_id = 'V14' and network = {{ selected_network() }}
),

pairs as (
    select a.edge_id as a_id, b.edge_id as b_id, st_intersection(a.geom, b.geom) as at_geom
    from edges as a
    join edges as b
      on a.edge_id < b.edge_id
     and a.geom && b.geom
     and st_crosses(a.geom, b.geom)
    where not exists (
        select 1 from accepted as x
        where (x.object_id = a.edge_id and x.related_id = b.edge_id)
           or (x.object_id = b.edge_id and x.related_id = a.edge_id)
    )
),

sides as (
    select a_id as edge_id, b_id as other_id, at_geom from pairs
    union all
    select b_id, a_id, at_geom from pairs
)

select
    'edge' as object_type,
    s.edge_id as object_id,
    jsonb_build_object(
        'crossing_edges', jsonb_agg(s.other_id order by s.other_id),
        'at', jsonb_agg(st_astext(s.at_geom) order by s.other_id)
    ) as details,
    e.geom
from sides as s
join edges as e on e.edge_id = s.edge_id
group by s.edge_id, e.geom
