{{ config(severity='error', tags=['validation', 'geometry'], meta={'rule_id': 'V07', 'severity': 'ERROR'}) }}
-- V07 (ERROR part): an edge end point is farther than the snap tolerance from its node, so
-- the drawn pipe does not reach the node it claims to connect.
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
where greatest(start_gap_m, end_gap_m) > {{ var('v07_snap_m') }}
