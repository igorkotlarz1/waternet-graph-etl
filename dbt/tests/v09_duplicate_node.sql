{{ config(severity='warn', tags=['validation', 'geometry'], meta={'rule_id': 'V09', 'severity': 'WARNING'}) }}
-- V09: two or more nodes (different IDs) within eps of each other. In every cluster the node
-- with the most connected edges (then the smallest ID) is kept; the others are reported.
with nodes as (
    select distinct on (node_id) node_id, geom
    from {{ ref('stg_nodes') }}
    where geom is not null and geometrytype(geom) = 'POINT' and not st_isempty(geom)
    order by node_id, line_no
),

degree as (
    select node_id, count(*) as edges
    from (
        select from_node as node_id from {{ ref('stg_edges') }}
        union all
        select to_node from {{ ref('stg_edges') }}
    ) as ends
    where node_id is not null
    group by node_id
),

clustered as (
    select
        n.node_id,
        n.geom,
        coalesce(d.edges, 0) as edges,
        st_clusterdbscan(n.geom, eps => {{ var('v09_eps_m') }}, minpoints => 2) over () as cluster
    from nodes as n
    left join degree as d on d.node_id = n.node_id
),

ranked as (
    select
        *,
        first_value(node_id) over w as kept_node,
        row_number() over w as rank_in_cluster,
        count(*) over (partition by cluster) as cluster_size
    from clustered
    where cluster is not null
    window w as (partition by cluster order by edges desc, node_id)
)

select
    'node' as object_type,
    node_id as object_id,
    jsonb_build_object(
        'kept_node', kept_node,
        'distance_m', round(st_distance(geom, (
            select k.geom from nodes as k where k.node_id = ranked.kept_node
        ))::numeric, 3),
        'cluster_size', cluster_size,
        'edges', edges
    ) as details,
    geom
from ranked
where rank_in_cluster > 1
