{{ config(materialized='table', tags=['gate']) }}
-- Pipes, pumps and valves that passed the quality gate: staging minus validation.quarantine
-- (which also holds every edge whose end node is quarantined, so both ends of every edge
-- here are in graph_nodes). Relationship type for Neo4j = edge_type (PIPE, PUMP, VALVE).
with warnings as (
    select object_id, array_agg(distinct rule_id order by rule_id) as warning_rules
    from {{ ref('issues') }}
    where object_type = 'edge' and severity = 'WARNING' and object_id is not null
    group by object_id
)

select
    e.run_id,
    e.edge_id,
    e.edge_type,
    e.from_node,
    e.to_node,
    e.length_m,
    e.diameter_mm,
    e.roughness,
    e.status,
    e.valve_type,
    w.warning_rules is not null as has_warning,
    coalesce(w.warning_rules, array[]::text[]) as warning_rules,
    st_astext(e.geom) as geom_wkt,
    e.geom
from {{ ref('stg_edges') }} as e
left join warnings as w on w.object_id = e.edge_id
where not exists (
    select 1
    from {{ ref('quarantine') }} as q
    where q.object_type = 'edge' and q.object_id = e.edge_id
)
