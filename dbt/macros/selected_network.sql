{#- Network name of the selected raw run (for per-network exceptions). -#}
{% macro selected_network() -%}
    (select network from {{ source('raw', 'runs') }} where run_id = {{ selected_run() }})
{%- endmacro %}
