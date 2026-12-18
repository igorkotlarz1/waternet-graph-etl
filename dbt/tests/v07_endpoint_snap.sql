{{ config(severity='warn', tags=['validation', 'geometry'], meta={'rule_id': 'V07', 'severity': 'WARNING'}) }}
-- V07 (WARNING part): an edge end point lies near, but not on, its node; within the snap
-- tolerance this is a drawing inaccuracy that can be snapped. Larger gaps: v07_endpoint_gap.
with gaps as ({{ endpoint_gaps() }})
select distinct
    'edge' as object_type,
    edge_id as object_id,
    jsonb_build_object(
        'from_node', from_node, 'to_node', to_node,
        'start_gap_m', round(start_gap_m::numeric, 3), 'end_gap_m', round(end_gap_m::numeric, 3)
    ) as details,
    geom
from gaps
where greatest(start_gap_m, end_gap_m) > {{ var('v07_min_gap_m') }}
  and greatest(start_gap_m, end_gap_m) <= {{ var('v07_snap_m') }}
