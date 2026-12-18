{{ config(severity='error', tags=['validation', 'geometry'], meta={'rule_id': 'V06', 'severity': 'ERROR'}) }}
-- V06: geometry must parse, be valid, non-empty, of the expected type and in the target SRID.
-- Missing geometry text is V02, so only rows with geom_wkt are checked.
with objects as (
    select 'node' as object_type, node_id as object_id, 'POINT' as expected_type,
           geom_wkt, geom_is_valid, geom
    from {{ ref('stg_nodes') }}
    union all
    select 'edge', edge_id, 'LINESTRING', geom_wkt, geom_is_valid, geom
    from {{ ref('stg_edges') }}
),

checked as (
    select
        object_type,
        object_id,
        geom,
        array_remove(array[
            case when geom is null then 'unparsable' end,
            case when geom is not null and not geom_is_valid then 'invalid' end,
            case when geom is not null and st_isempty(geom) then 'empty' end,
            case when geom is not null and geometrytype(geom) <> expected_type then 'wrong_type' end,
            case when geom is not null and st_srid(geom) <> {{ var('target_srid') }} then 'wrong_srid' end
        ], null) as problems,
        expected_type,
        geometrytype(geom) as actual_type,
        st_srid(geom) as srid
    from objects
    where geom_wkt is not null
)

select
    object_type,
    object_id,
    jsonb_build_object(
        'problems', to_jsonb(problems),
        'expected_type', expected_type,
        'actual_type', actual_type,
        'srid', srid
    ) as details,
    geom
from checked
where cardinality(problems) > 0
