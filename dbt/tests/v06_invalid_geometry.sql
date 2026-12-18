{{ config(severity='error', tags=['validation', 'geometry'], meta={'rule_id': 'V06', 'severity': 'ERROR'}) }}
-- V06: geometry must parse, be valid, non-empty, of the expected type and in the target SRID.
-- Staging drops geometry in another SRID, so the text is parsed again here to report it.
-- Missing geometry text is V02, so only rows with geom_wkt are checked.
with objects as (
    select 'node' as object_type, node_id as object_id, 'POINT' as expected_type, geom_wkt
    from {{ ref('stg_nodes') }}
    union all
    select 'edge', edge_id, 'LINESTRING', geom_wkt
    from {{ ref('stg_edges') }}
),

parsed as (
    select *, staging.try_geom(geom_wkt, {{ var('target_srid') }}) as g
    from objects
    where geom_wkt is not null
),

checked as (
    select
        object_type,
        object_id,
        expected_type,
        g,
        array_remove(array[
            case when g is null then 'unparsable' end,
            case when g is not null and not st_isvalid(g) then 'invalid' end,
            case when g is not null and st_isempty(g) then 'empty' end,
            case when g is not null and geometrytype(g) <> expected_type then 'wrong_type' end,
            case when g is not null and st_srid(g) <> {{ var('target_srid') }} then 'wrong_srid' end
        ], null) as problems
    from parsed
)

select distinct
    object_type,
    object_id,
    jsonb_build_object(
        'problems', to_jsonb(problems),
        'expected_type', expected_type,
        'actual_type', geometrytype(g),
        'srid', st_srid(g)
    ) as details,
    -- Reported geometry only when it is in the target CRS (validation tables stay 2180).
    case when st_srid(g) = {{ var('target_srid') }} then g end as geom
from checked
where cardinality(problems) > 0
