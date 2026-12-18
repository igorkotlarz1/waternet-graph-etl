{#- The raw run to validate: var('run_id') or the latest load in raw.runs. -#}
{% macro selected_run() -%}
    {%- if var('run_id') is not none -%}
        {{ var('run_id') | int }}::bigint
    {%- else -%}
        (select max(run_id) from {{ source('raw', 'runs') }})
    {%- endif -%}
{%- endmacro %}
