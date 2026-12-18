{#- Cast a raw text column to double precision; anything that is not a number becomes null
    (and is then reported by V02 where the column is required). -#}
{% macro to_number(column) -%}
    case
        when trim({{ column }}) ~ '^[-+]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][-+]?[0-9]+)?$'
            then trim({{ column }})::double precision
    end
{%- endmacro %}
