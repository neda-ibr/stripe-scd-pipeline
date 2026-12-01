{#
  Change stream for one entity: one row per version of each object, in order.

  tracked: output column -> JSON path into the Stripe object, optionally with a type
  after '::' ('$.unit_amount::bigint'). Type 'epoch' turns Unix seconds into a UTC
  timestamp without time zone, so the value (and row_hash) does not depend on the
  session time zone. Default type is varchar.

  Rows per object id:
    - has a *.created event -> events only, history_complete = true
    - else has events       -> one 'inferred' row (earliest event's object with its
                               previous_attributes merged back) dated object.created,
                               then the events; history_complete = false
    - else                  -> the baseline row dated object.created; history_complete = false

  Order within an id: changed_at, source rank (inferred/baseline before event),
  type_rank, _run_id, _api_rank desc. A row is dropped when its row_hash equals the
  previous row's and it is not a delete (see `collapsed`).
#}

{% macro stripe_tracked_value(spec) -%}
{%- set parts = spec.split('::') -%}
{%- set path = parts[0] -%}
{%- set typ = parts[1] if parts | length > 1 else 'varchar' -%}
{%- if typ == 'epoch' -%}
(to_timestamp(json_extract(object, '{{ path }}')::bigint) at time zone 'UTC')
{%- else -%}
json_extract_string(object, '{{ path }}')::{{ typ }}
{%- endif -%}
{%- endmacro %}

{% macro stripe_change_stream(entity, tracked) %}

with events as (

    select *
    from {{ ref('stg_stripe__events') }}
    where entity = '{{ entity }}'

),

baseline as (

    select *
    from {{ ref('stg_stripe__baseline') }}
    where entity = '{{ entity }}'

),

ranked_events as (

    select
        *,
        row_number() over (
            partition by object_id
            order by event_created_at, type_rank, _run_id, _api_rank desc
        ) as event_seq,
        bool_or(event_type like '%.created') over (partition by object_id) as has_created
    from events

),

event_rows as (

    select
        object_id,
        event_created_at as changed_at,
        'event' as source,
        1 as source_rank,
        event_id,
        event_type,
        object,
        has_created as history_complete,
        type_rank,
        _api_rank,
        _run_id,
        _loaded_at
    from ranked_events

),

-- State before the earliest held event, for objects whose created event is not held.
inferred_objects as (

    select
        e.object_id,
        -- previous_attributes can be SQL null or JSON null; merge only a real object.
        case
            when json_type(e.previous_attributes) = 'OBJECT'
                then json_merge_patch(e.object, e.previous_attributes)
            else e.object
        end as object,
        e.event_created_at,
        coalesce(b._extracted_at, e._loaded_at) as _loaded_at
    from ranked_events as e
    left join baseline as b
        on e.object_id = b.object_id
    where e.event_seq = 1
        and not e.has_created

),

inferred_rows as (

    select
        object_id,
        -- never after the first event (test-clock created can be later than real time);
        -- on a tie source_rank still sorts this row first. least() ignores a null created.
        least(
            to_timestamp(json_extract(object, '$.created')::bigint),
            event_created_at
        ) as changed_at,
        'inferred' as source,
        0 as source_rank,
        null as event_id,
        null as event_type,
        object,
        false as history_complete,
        null::integer as type_rank,
        null::integer as _api_rank,
        null as _run_id,
        _loaded_at
    from inferred_objects

),

baseline_rows as (

    select
        b.object_id,
        b.object_created_at as changed_at,
        'baseline' as source,
        0 as source_rank,
        null as event_id,
        null as event_type,
        b.object,
        false as history_complete,
        null::integer as type_rank,
        null::integer as _api_rank,
        null as _run_id,
        b._extracted_at as _loaded_at
    from baseline as b
    where not exists (select 1 from events as e where e.object_id = b.object_id)

),

unioned as (

    select * from event_rows
    union all
    select * from inferred_rows
    union all
    select * from baseline_rows

),

extracted as (

    select
        object_id,
        changed_at,
        source,
        source_rank,
        event_id,
        event_type,
        coalesce(event_type in ('customer.deleted', 'product.deleted'), false) as is_deleted,
        history_complete,
        {%- for col, spec in tracked.items() %}
        {{ stripe_tracked_value(spec) }} as {{ col }},
        {%- endfor %}
        type_rank,
        _api_rank,
        _run_id,
        _loaded_at
    from unioned

),

hashed as (

    select
        *,
        {{ tracked_hash(tracked.keys() | list) }} as row_hash
    from extracted

),

-- lag over all rows (not only kept ones) is enough: a dropped row has the same hash as
-- the row kept before it, so the previous row's hash always equals the last kept row's.
collapsed as (

    select
        *,
        lag(row_hash) over (
            partition by object_id
            order by changed_at, source_rank, type_rank, _run_id, _api_rank desc
        ) as prev_row_hash
    from hashed

)

select
    object_id,
    changed_at,
    source,
    event_id,
    event_type,
    is_deleted,
    history_complete,
    {%- for col in tracked.keys() %}
    {{ col }},
    {%- endfor %}
    row_hash,
    row_number() over (
        partition by object_id
        order by changed_at, source_rank, type_rank, _run_id, _api_rank desc
    ) as order_seq,
    type_rank,
    _api_rank,
    _run_id,
    _loaded_at
from collapsed
where prev_row_hash is null
    or row_hash != prev_row_hash
    or is_deleted

{% endmacro %}
