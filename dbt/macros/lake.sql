{# Read raw JSONL objects from the lake. lake_root: env LAKE_ROOT wins, else var lake_root (default: the fixtures). #}
{% macro lake_root() -%}
{{ env_var('LAKE_ROOT', var('lake_root')) }}
{%- endmacro %}

{% macro read_lake(glob) -%}
read_ndjson_objects('{{ lake_root() }}/{{ glob }}', filename=true)
{%- endmacro %}
