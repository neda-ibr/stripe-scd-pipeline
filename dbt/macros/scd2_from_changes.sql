{#
  SCD2 dimension from a change stream (int_<entity>__changes, see stripe_change_stream).

  One row per version: [valid_from, valid_to), valid_to = next version's valid_from, null
  on the current (last) row. Versions are ordered by the stream's order_seq. When several
  change rows of an id share changed_at, only the last by order_seq (the final state of
  that second) is kept, so valid_from is unique per id and valid_from < valid_to.

  <entity>_sk = md5(<entity>_id || '|' || valid_from as UTC text); the UTC cast keeps the
  key independent of the session time zone.

  Incremental (delete+insert on <entity>_id): ids with change rows loaded after the dim's
  max(_loaded_at) get their whole chain rebuilt from the stream; other ids produce no rows
  and keep what is stored. An empty dim counts every id as changed.
#}
{% macro scd2_from_changes(changes_model, entity) %}
{%- set id_col = entity ~ '_id' -%}
{%- set stream_cols = [
    'object_id', 'changed_at', 'source', 'event_id', 'event_type', 'is_deleted',
    'history_complete', 'row_hash', 'order_seq', 'type_rank', '_api_rank', '_run_id',
    '_loaded_at',
] -%}

with changes as (

    select *
    from {{ ref(changes_model) }}
    {%- if is_incremental() %}
    where object_id in (
        select distinct object_id
        from {{ ref(changes_model) }}
        where _loaded_at > (
            select coalesce(max(_loaded_at), '1900-01-01 00:00:00+00'::timestamptz)
            from {{ this }}
        )
    )
    {%- endif %}

),

-- final state of each second
versions as (

    select *
    from changes
    qualify row_number() over (
        partition by object_id, changed_at
        order by order_seq desc
    ) = 1

),

windowed as (

    select
        *,
        changed_at as valid_from,
        lead(changed_at) over (partition by object_id order by order_seq) as valid_to
    from versions

)

select
    md5(object_id || '|' || cast(valid_from at time zone 'UTC' as varchar)) as {{ entity }}_sk,
    object_id as {{ id_col }},
    * exclude ({{ stream_cols | join(', ') }}, valid_from, valid_to),
    valid_from,
    valid_to,
    valid_to is null as is_current,
    is_deleted,
    history_complete,
    row_hash,
    _loaded_at
from windowed

{% endmacro %}
