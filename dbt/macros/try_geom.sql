{#- Geometry parsing that never aborts the build. staging.try_geom(wkt, srid) accepts WKT or
    EWKT, keeps an explicit SRID (so V06 can report a wrong one), assigns `srid` when the text
    has none, and returns NULL for text PostGIS cannot parse. Created by on-run-start. -#}
{% macro create_try_geom() %}
create schema if not exists staging;
create or replace function staging.try_geom(wkt text, srid integer)
returns geometry
language plpgsql
immutable
as $fn$
declare
    g geometry;
begin
    if wkt is null or btrim(wkt) = '' then
        return null;
    end if;
    g := st_geomfromewkt(wkt);
    if st_srid(g) = 0 then
        g := st_setsrid(g, srid);
    end if;
    return g;
exception when others then
    return null;
end;
$fn$;
{% endmacro %}
