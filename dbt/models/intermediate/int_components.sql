-- One row per node ID: its degree and its connected component (Session 9, V12/V13/V15).
-- Edges are taken as undirected and regardless of status (topology, not hydraulics); only
-- edges whose both end nodes exist count. To stay linear in the network size, the recursive
-- CTE first walks out from all sources together (one row per reached node); only the nodes
-- it cannot reach get a full reachability walk to label their (usually small) components.
-- The component ID is the smallest node ID in the component ('source' for the supplied part).
with recursive nodes as (
    select node_id, coalesce(bool_or(node_type in ('TANK', 'RESERVOIR')), false) as is_source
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

supplied (node_id) as (
    select node_id from nodes where is_source
    union
    select u.b
    from supplied as s
    join undirected as u on u.a = s.node_id
),

stranded as (
    select node_id from nodes
    except
    select node_id from supplied
),

stranded_reach (node_id, reached) as (
    select node_id, node_id from stranded
    union
    select r.node_id, u.b
    from stranded_reach as r
    join undirected as u on u.a = r.reached
),

labels as (
    select node_id, 'source' as component_id, true as has_source from supplied
    union all
    select node_id, min(reached), false from stranded_reach group by node_id
),

-- Degree counts edge ends: a duplicated row (V01) counts once, a self-loop twice.
edge_ends as (
    select distinct edge_id, 'from' as end_name, from_node as node_id
    from {{ ref('stg_edges') }}
    where from_node is not null
    union
    select distinct edge_id, 'to', to_node
    from {{ ref('stg_edges') }}
    where to_node is not null
),

degree as (
    select node_id, count(*) as degree from edge_ends group by node_id
)

select
    l.node_id,
    coalesce(d.degree, 0) as degree,
    l.component_id,
    count(*) over (partition by l.component_id) as component_size,
    l.has_source as component_has_source
from labels as l
left join degree as d on d.node_id = l.node_id
