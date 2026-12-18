{{ config(severity='warn', tags=['validation', 'domain'], meta={'rule_id': 'V16', 'severity': 'WARNING'}) }}
-- V16: a junction whose elevation deviates from the median of its neighbours by more than
-- v16_mad_k scaled MADs (MAD of all junction deviations) and by more than v16_min_dev_m.
-- Tanks and reservoirs are left out: their elevation_m holds a water level or head. A median
-- needs at least v16_min_neighbours junction neighbours: with one neighbour there is no way
-- to tell which of the two elevations is wrong (e.g. a pump discharge node next to a valley).
-- Only local maxima of the deviation are reported: a spike also shifts its neighbours'
-- medians, but their deviation stays smaller than the spike's own.
with junctions as (
    select distinct on (node_id) node_id, elevation_m, geom
    from {{ ref('stg_nodes') }}
    where node_type = 'JUNCTION' and elevation_m is not null
    order by node_id, line_no
),

neighbours as (
    -- Distinct pairs: parallel pipes must not count one neighbour twice.
    select from_node as node_id, to_node as other_id from {{ ref('stg_edges') }}
    union
    select to_node, from_node from {{ ref('stg_edges') }}
),

local as (
    select
        j.node_id,
        j.elevation_m,
        j.geom,
        percentile_cont(0.5) within group (order by o.elevation_m) as neighbour_median,
        count(*) as neighbours
    from junctions as j
    join neighbours as nb on nb.node_id = j.node_id and nb.other_id <> j.node_id
    join junctions as o on o.node_id = nb.other_id
    group by j.node_id, j.elevation_m, j.geom
    having count(*) >= {{ var('v16_min_neighbours') }}
),

deviation as (
    select *, abs(elevation_m - neighbour_median) as dev from local
),

spread as (
    select percentile_cont(0.5) within group (order by dev) as mad from deviation
),

local_max as (
    select d.node_id
    from deviation as d
    where d.dev >= all (
        select o.dev
        from neighbours as nb
        join deviation as o on o.node_id = nb.other_id
        where nb.node_id = d.node_id and nb.other_id <> d.node_id
    )
)

select
    'node' as object_type,
    d.node_id as object_id,
    jsonb_build_object(
        'elevation_m', d.elevation_m,
        'neighbour_median_m', round(d.neighbour_median::numeric, 3),
        'deviation_m', round(d.dev::numeric, 3),
        'threshold_m', round(greatest(
            {{ var('v16_mad_k') }} * 1.4826 * s.mad, {{ var('v16_min_dev_m') }}
        )::numeric, 3),
        'neighbours', d.neighbours
    ) as details,
    d.geom
from deviation as d
join local_max as m on m.node_id = d.node_id
cross join spread as s
where d.dev > greatest({{ var('v16_mad_k') }} * 1.4826 * s.mad, {{ var('v16_min_dev_m') }})
