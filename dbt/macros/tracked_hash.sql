{# md5 of the tracked columns joined with '|'; null becomes '∅' so null and '' differ. #}
{% macro tracked_hash(columns) -%}
md5(concat_ws('|'
{%- for col in columns %},
    coalesce(cast({{ col }} as varchar), '∅')
{%- endfor %}
))
{%- endmacro %}
