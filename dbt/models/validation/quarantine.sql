{{ config(materialized='table', tags=['gate']) }}
-- Quality gate (invariant 3, docs/context.md section 5): one row per object that must not
-- reach marts. An object is quarantined when
--   * reason 'error': at least one ERROR finding in validation.issues (rule_ids lists them;
--     all copies of a duplicated ID share the ID, so all of them are held back), or
--   * reason 'endpoint_quarantined': an edge whose from_node or to_node is quarantined or
--     missing, so loading it would create a relationship to a node that is not in the graph
--     (related_nodes lists those nodes).
-- An edge can have both reasons; the 'error' row wins and keeps the cascade nodes.
with errors as (
    select object_type, object_id, array_agg(distinct rule_id order by rule_id) as rule_ids
    from {{ ref('issues') }}
    where severity = 'ERROR' and object_id is not null
    group by object_type, object_id
),

held_nodes as (
    select object_id as node_id from errors where object_type = 'node'
),

good_nodes as (
    select distinct n.node_id
    from {{ ref('stg_nodes') }} as n
    where n.node_id is not null
      and n.node_id not in (select node_id from held_nodes)
),

cascade as (
    select
        e.edge_id as object_id,
        array_agg(distinct x.node_id order by x.node_id) as related_nodes
    from {{ ref('stg_edges') }} as e
    cross join lateral (values (e.from_node), (e.to_node)) as x (node_id)
    where e.edge_id is not null
      and (x.node_id is null or x.node_id not in (select node_id from good_nodes))
    group by e.edge_id
),

edge_errors as (
    select object_id, rule_ids from errors where object_type = 'edge'
)

select {{ selected_run() }} as run_id, object_type, object_id, 'error' as reason, rule_ids,
    array[]::text[] as related_nodes
from errors
where object_type <> 'edge'
union all
select
    {{ selected_run() }},
    'edge',
    coalesce(er.object_id, c.object_id),
    case when er.object_id is not null then 'error' else 'endpoint_quarantined' end,
    coalesce(er.rule_ids, array[]::text[]),
    coalesce(array_remove(c.related_nodes, null), array[]::text[])
from edge_errors as er
full join cascade as c on er.object_id = c.object_id
