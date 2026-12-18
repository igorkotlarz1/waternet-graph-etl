{{ config(materialized='table', tags=['gate']) }}
-- Nodes that passed the quality gate: staging minus validation.quarantine. Only this
-- schema is loaded into Neo4j (invariant 3). Objects with WARNING findings are kept and
-- flagged (has_warning, warning_rules). No other filter is applied here: anything the gate
-- should have held back is caught by the gate tests in marts/schema.yml.
with warnings as (
    select object_id, array_agg(distinct rule_id order by rule_id) as warning_rules
    from {{ ref('issues') }}
    where object_type = 'node' and severity = 'WARNING' and object_id is not null
    group by object_id
)

select
    n.run_id,
    n.node_id,
    n.node_type,
    initcap(n.node_type) as label,
    n.elevation_m,
    n.base_demand_lps,
    st_x(n.geom) as x,
    st_y(n.geom) as y,
    w.warning_rules is not null as has_warning,
    coalesce(w.warning_rules, array[]::text[]) as warning_rules,
    n.geom
from {{ ref('stg_nodes') }} as n
left join warnings as w on w.object_id = n.node_id
where not exists (
    select 1
    from {{ ref('quarantine') }} as q
    where q.object_type = 'node' and q.object_id = n.node_id
)
