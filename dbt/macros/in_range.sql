{#- V04: rows whose value lies outside [min_value, max_value]. Nulls are left to V02.
    min_inclusive=false turns the lower bound into "greater than" (e.g. length > 0). -#}
{% test in_range(model, column_name, min_value=none, max_value=none, min_inclusive=true) %}
select *
from {{ model }}
where {{ column_name }} is not null
  and (
    {% if min_value is not none -%}
        {{ column_name }} {{ '<' if min_inclusive else '<=' }} {{ min_value }}
    {%- else -%} false {%- endif %}
    or
    {% if max_value is not none -%}
        {{ column_name }} > {{ max_value }}
    {%- else -%} false {%- endif %}
  )
{% endtest %}
