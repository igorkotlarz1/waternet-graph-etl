{{ config(materialized='table', tags=['gate']) }}
-- One row per finding of a validation rule in the selected run (docs/context.md section 4).
-- At compile time the model walks dbt's graph and takes every test that carries
-- meta.rule_id; at run time it unions their store_failures tables (validation.<test name>),
-- which `dbt test` has just rewritten. Two shapes are normalised here:
--   * row tests on staging (V01-V05: unique_rows, not_null, accepted_values_rows, in_range,
--     relationships_rows) store whole staging rows; the object ID is node_id or edge_id,
--     details names the column and the value that failed;
--   * singular tests (V06-V16) already return object_type, object_id, details, geom.
-- Geometry in another SRID (possible in V06 findings) is dropped, so geom is EPSG:2180 only.
-- It runs after `dbt test` (tag gate, see etl/transform.py), never before.
{%- set parts = [] -%}
{%- if execute -%}
  {%- for node in graph.nodes.values()
        | selectattr('resource_type', 'equalto', 'test')
        | selectattr('package_name', 'equalto', project_name)
        | sort(attribute='name') -%}
    {%- set meta = node.config.get('meta') or {} -%}
    {%- if meta.get('rule_id') -%}
      {%- set rel = adapter.get_relation(database=target.database, schema=node.schema, identifier=node.alias) -%}
      {%- if rel is not none -%}
        {%- do parts.append({'node': node, 'rel': rel, 'meta': meta}) -%}
      {%- endif -%}
    {%- endif -%}
  {%- endfor -%}
{%- endif %}

{% if parts | length == 0 %}
select
    null::bigint as run_id, null::text as rule_id, null::text as severity,
    null::text as check_name, null::text as object_type, null::text as object_id,
    null::bigint as line_no, null::jsonb as details, null::geometry as geom
where false
{% else %}
{%- for p in parts %}
{%- set node = p.node %}
{%- set tm = node.get('test_metadata') %}
{%- if tm %}
{#- Row test: attached to stg_nodes or stg_edges. -#}
{%- set is_node = (node.get('attached_node') or '').endswith('.stg_nodes') %}
{%- set id_col = 'node_id' if is_node else 'edge_id' %}
{%- set col = tm.kwargs.get('column_name') or node.get('column_name') %}
select
    {{ selected_run() }} as run_id,
    '{{ p.meta.rule_id }}'::text as rule_id,
    '{{ p.meta.severity }}'::text as severity,
    '{{ node.name }}'::text as check_name,
    '{{ "node" if is_node else "edge" }}'::text as object_type,
    f.{{ id_col }}::text as object_id,
    f.line_no::bigint as line_no,
    jsonb_build_object('column', '{{ col }}', 'value', f.{{ col }}::text) as details,
    case when st_srid(f.geom::geometry) = {{ var('target_srid') }} then f.geom::geometry end as geom
from {{ p.rel }} as f
{%- else %}
{#- Singular test: object_type, object_id, details, geom. -#}
select
    {{ selected_run() }} as run_id,
    '{{ p.meta.rule_id }}'::text as rule_id,
    '{{ p.meta.severity }}'::text as severity,
    '{{ node.name }}'::text as check_name,
    f.object_type::text as object_type,
    f.object_id::text as object_id,
    null::bigint as line_no,
    f.details::jsonb as details,
    case when st_srid(f.geom::geometry) = {{ var('target_srid') }} then f.geom::geometry end as geom
from {{ p.rel }} as f
{%- endif %}
{{ "union all\n" if not loop.last }}
{%- endfor %}
{% endif %}
