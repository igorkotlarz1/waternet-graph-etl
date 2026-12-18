-- Typed edges (pipes, pumps, valves) of one raw run; see stg_nodes for the conventions.
with source as (
    select *
    from {{ source('raw', 'edges') }}
    where run_id = {{ selected_run() }}
),

parsed as (
    select
        run_id,
        line_no,
        edge_id,
        edge_type,
        from_node,
        to_node,
        {{ to_number('length_m') }} as length_m,
        {{ to_number('length_m_epanet') }} as length_m_epanet,
        {{ to_number('diameter_mm') }} as diameter_mm,
        {{ to_number('roughness') }} as roughness,
        status,
        valve_type,
        geom_wkt,
        st_setsrid(st_geomfromtext(geom_wkt), {{ var('target_srid') }}) as geom_raw
    from source
)

select
    run_id,
    line_no,
    edge_id,
    edge_type,
    from_node,
    to_node,
    length_m,
    length_m_epanet,
    diameter_mm,
    roughness,
    status,
    valve_type,
    geom_wkt,
    st_isvalid(geom_raw) as geom_is_valid,
    case when st_isvalid(geom_raw) then geom_raw else st_makevalid(geom_raw) end as geom
from parsed
