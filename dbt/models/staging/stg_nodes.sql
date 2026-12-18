-- Typed nodes of one raw run. Raw values are kept (no trimming or upper-casing), so the
-- rules see the data as received. Geometry is parsed with staging.try_geom (NULL when the
-- text cannot be parsed, SRID 2180 unless the text names another) and made valid; the
-- original validity is kept in geom_is_valid for V06.
with source as (
    select *
    from {{ source('raw', 'nodes') }}
    where run_id = {{ selected_run() }}
),

parsed as (
    select
        run_id,
        line_no,
        node_id,
        node_type,
        {{ to_number('elevation_m') }} as elevation_m,
        {{ to_number('base_demand_lps') }} as base_demand_lps,
        geom_wkt,
        staging.try_geom(geom_wkt, {{ var('target_srid') }}) as geom_raw
    from source
)

select
    run_id,
    line_no,
    node_id,
    node_type,
    elevation_m,
    base_demand_lps,
    geom_wkt,
    st_isvalid(geom_raw) as geom_is_valid,
    case when st_isvalid(geom_raw) then geom_raw else st_makevalid(geom_raw) end as geom
from parsed
