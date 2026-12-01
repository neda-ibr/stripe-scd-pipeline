{#
  SCD2 windows per id (column_name), ordered by valid_from: each valid_to equals the next
  valid_from (null on the last row), valid_from < valid_to, exactly one row has a null
  valid_to, and is_current is true exactly on that row. Returns the offending rows.
#}
{% test scd2_valid_windows(model, column_name) %}

with windows as (

    select
        {{ column_name }} as scd_id,
        valid_from,
        valid_to,
        is_current,
        lead(valid_from) over (partition by {{ column_name }} order by valid_from) as next_valid_from,
        count(*) filter (where valid_to is null) over (partition by {{ column_name }}) as open_rows
    from {{ model }}

)

select *
from windows
where valid_to is distinct from next_valid_from
    or valid_from >= valid_to
    or is_current is distinct from (valid_to is null)
    or open_rows != 1

{% endtest %}
