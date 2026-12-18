{{ config(severity='error', tags=['validation', 'topology'], meta={'rule_id': 'V11', 'severity': 'ERROR'}) }}
-- V11: an edge that starts and ends at the same node.
select distinct
    'edge' as object_type,
    edge_id as object_id,
    jsonb_build_object('node', from_node, 'edge_type', edge_type) as details,
    geom
from {{ ref('stg_edges') }}
where from_node is not null and from_node = to_node
