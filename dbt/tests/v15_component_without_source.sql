{{ config(severity='error', tags=['validation', 'topology'], meta={'rule_id': 'V15', 'severity': 'ERROR'}) }}
-- V15: every connected component needs a supply source (tank or reservoir); each node of a
-- component without one is reported, since no water can reach it.
select distinct on (n.node_id)
    'node' as object_type,
    n.node_id as object_id,
    jsonb_build_object(
        'component_id', c.component_id,
        'component_size', c.component_size
    ) as details,
    n.geom
from {{ ref('int_components') }} as c
join {{ ref('stg_nodes') }} as n on n.node_id = c.node_id
where not c.component_has_source
order by n.node_id, n.line_no
