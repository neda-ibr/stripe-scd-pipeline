with parsed as (

    select
        json_extract_string(json, '$.id') as event_id,
        json_extract_string(json, '$.type') as event_type,
        json_extract_string(json, '$.data.object.id') as object_id,
        json_extract(json, '$.data.object') as object,
        json_extract(json, '$.data.previous_attributes') as previous_attributes,
        to_timestamp(json_extract(json, '$.created')::bigint) as event_created_at,
        json_extract_string(json, '$._extracted_at')::timestamptz as _extracted_at,
        coalesce(
            json_extract_string(json, '$._run_id'),
            regexp_extract(filename, 'run_id=([^/]+)/', 1)
        ) as _run_id,
        json_extract(json, '$._api_rank')::int as _api_rank
    from {{ read_lake('entity=events/kind=incremental/**/*.jsonl') }}

),

typed as (

    select
        *,
        {{ stripe_event_entity('event_type') }} as entity,
        {{ stripe_event_type_rank('event_type') }} as type_rank
    from parsed

),

deduped as (

    select
        *,
        row_number() over (
            partition by event_id
            order by _extracted_at asc, _run_id asc
        ) as rn
    from typed
    where entity is not null

)

select
    event_id,
    event_type,
    entity,
    object_id,
    object,
    previous_attributes,
    event_created_at,
    type_rank,
    _api_rank,
    _extracted_at,
    _extracted_at as _loaded_at,
    _run_id
from deduped
where rn = 1
