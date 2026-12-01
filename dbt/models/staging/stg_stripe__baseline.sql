with raw as (

    select
        json,
        filename,
        regexp_extract(filename, 'entity=([a-z_]+)/', 1) as entity_plural
    from {{ read_lake('entity=*/kind=baseline/**/*.jsonl') }}

),

parsed as (

    select
        regexp_replace(entity_plural, 's$', '') as entity,
        json_extract_string(json, '$.id') as object_id,
        json as object,
        to_timestamp(json_extract(json, '$.created')::bigint) as object_created_at,
        json_extract_string(json, '$._extracted_at')::timestamptz as _extracted_at,
        coalesce(
            json_extract_string(json, '$._run_id'),
            regexp_extract(filename, 'run_id=([^/]+)/', 1)
        ) as _run_id
    from raw

),

latest as (

    select
        *,
        row_number() over (
            partition by entity, object_id
            order by _extracted_at desc, _run_id desc
        ) as rn
    from parsed

)

select
    entity || '|' || object_id as baseline_key,
    entity,
    object_id,
    object,
    object_created_at,
    _extracted_at,
    _run_id
from latest
where rn = 1
