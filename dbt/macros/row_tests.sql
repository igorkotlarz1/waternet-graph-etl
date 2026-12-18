{#- Row-level variants of dbt's unique / accepted_values / relationships tests. The built-in
    tests store aggregated values (value + count); these store the offending rows, so every
    finding in validation.* carries the object ID (needed for the quality gate and for
    evaluation against ground_truth.csv). -#}

{% test unique_rows(model, column_name) %}
select *
from {{ model }}
where {{ column_name }} in (
    select {{ column_name }}
    from {{ model }}
    where {{ column_name }} is not null
    group by {{ column_name }}
    having count(*) > 1
)
{% endtest %}

{% test accepted_values_rows(model, column_name, values) %}
select *
from {{ model }}
where {{ column_name }} is not null
  and {{ column_name }} not in (
    {%- for v in values %}'{{ v }}'{{ "," if not loop.last }}{% endfor -%}
  )
{% endtest %}

{% test relationships_rows(model, column_name, to, field) %}
select child.*
from {{ model }} as child
left join {{ to }} as parent
    on child.{{ column_name }} = parent.{{ field }}
where child.{{ column_name }} is not null
  and parent.{{ field }} is null
{% endtest %}
