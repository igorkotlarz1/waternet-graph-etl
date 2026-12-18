-- One row per node ID: its degree and its connected component (Session 9, V12/V13/V15).
-- Edges are taken as undirected and regardless of status (topology, not hydraulics); only
-- edges whose both end nodes exist count. Components come from a recursive reachability
-- CTE; the component ID is the smallest node ID in it.
with recursive nodes as (
    select node_id, bool_or(node_type in ('TANK', 'RESERVOIR')) as is_source
    from {{ ref('stg_nodes') }}
    where node_id is not null
    group by node_id
),

links as (
    select distinct e.from_node as a, e.to_node as b
    from {{ ref('stg_edges') }} as e
    join nodes as f on f.node_id = e.from_node
    join nodes as t on t.node_id = e.to_node
),

undirected as (
    select a, b from links
    union
    select b, a from links
),

reach (node_id, reached) as (
    select node_id, node_id from nodes
    union
    select r.node_id, u.b
    from reach as r
    join undirected as u on u.a = r.reached
),

degree as (
    select node_id, count(*) as degree
    from (
        select from_node as node_id from {{ ref('stg_edges') }}
        union all
        select to_node from {{ ref('stg_edges') }}
    ) as ends
    where node_id is not null
    group by node_id
),

labelled as (
    select node_id, min(reached) as component_id
    from reach
    group by node_id
)

select
    l.node_id,
    coalesce(d.degree, 0) as degree,
    l.component_id,
    count(*) over (partition by l.component_id) as component_size,
    bool_or(n.is_source) over (partition by l.component_id) as component_has_source
from labelled as l
join nodes as n on n.node_id = l.node_id
left join degree as d on d.node_id = l.node_id
