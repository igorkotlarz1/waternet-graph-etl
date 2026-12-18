{{ config(severity='warn', tags=['validation', 'geometry'], meta={'rule_id': 'V08', 'severity': 'WARNING'}) }}
-- V08: the length attribute of a pipe or valve differs from its geometric length by more
-- than the tolerance (ADR-009: length_m should equal ST_Length).
with measured as (
    select edge_id, edge_type, length_m, st_length(geom) as geom_length_m, geom
    from {{ ref('stg_edges') }}
    where edge_type in ('PIPE', 'VALVE')
      and length_m is not null
      and geom is not null and geometrytype(geom) = 'LINESTRING'
)

select distinct
    'edge' as object_type,
    edge_id as object_id,
    jsonb_build_object(
        'length_m', length_m,
        'geom_length_m', round(geom_length_m::numeric, 3),
        'ratio', round((length_m / geom_length_m)::numeric, 3)
    ) as details,
    geom
from measured
where geom_length_m > 0
  and abs(length_m - geom_length_m) / geom_length_m > {{ var('v08_tolerance') }}
