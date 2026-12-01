{#
  One row per invoice: its latest state. Latest = last event by the change-stream order
  key (event_created_at, type_rank, _run_id, _api_rank desc); the baseline row is used only
  for invoices with no events.
  invoice_created_at is real time (earliest event, else the object's created) so it lines up
  with dimension valid_from; invoice_date is the object's own created, which is test-clock
  time for simulated invoices.
#}

with events as (

    select
        *,
        row_number() over (
            partition by object_id
            order by event_created_at desc, type_rank desc, _run_id desc, _api_rank asc
        ) as rn_desc,
        min(event_created_at) over (partition by object_id) as first_event_at
    from {{ ref('stg_stripe__events') }}
    where entity = 'invoice'

),

latest_events as (

    select object_id, object, first_event_at as invoice_created_at, _loaded_at
    from events
    where rn_desc = 1

),

baseline_only as (

    select b.object_id, b.object, b.object_created_at as invoice_created_at, b._extracted_at as _loaded_at
    from {{ ref('stg_stripe__baseline') }} as b
    where b.entity = 'invoice'
        and not exists (select 1 from events as e where e.object_id = b.object_id)

),

latest as (

    select * from latest_events
    union all
    select * from baseline_only

)

select
    object_id as invoice_id,
    json_extract_string(object, '$.customer') as customer_id,
    json_extract_string(object, '$.parent.subscription_details.subscription') as subscription_id,
    json_extract_string(object, '$.status') as status,
    json_extract_string(object, '$.currency') as currency,
    json_extract_string(object, '$.subtotal')::bigint as subtotal,
    invoice_created_at,
    to_timestamp(json_extract(object, '$.created')::bigint) as invoice_date,
    json_extract(object, '$.lines.data') as lines,
    _loaded_at
from latest
