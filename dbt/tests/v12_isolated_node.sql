{{ config(severity='warn', tags=['validation', 'topology'], meta={'rule_id': 'V12', 'severity': 'WARNING'}) }}
-- V12: a node that no edge refers to.
select distinct on (n.node_id)
    'node' as object_type,
    n.node_id as object_id,
    jsonb_build_object('node_type', n.node_type) as details,
    n.geom
from {{ ref('stg_nodes') }} as n
join {{ ref('int_components') }} as c on c.node_id = n.node_id
where c.degree = 0
order by n.node_id, n.line_no
