{#
  One row per invoice line. Each key is the stored <entity>_sk of the dimension version in
  force at invoice_created_at (real time, not the test-clock invoice_date):
  valid_from <= invoice_created_at < coalesce(valid_to, 'infinity'). If an invoice predates an
  id's first version (timestamps are second-resolution), the id's earliest version is used.

  Line JSON (API 2026-11-18.endive): pricing.price_details.price / .product; proration at
  parent.subscription_item_details.proration or parent.invoice_item_details.proration.
  subscription_sk comes from the invoice's subscription (null for one-off invoices);
  product_sk is null when the line has no price.
  is_adhoc_price: the line names a price with no dim_price version (inline price_data prices
  never emit price.* events). Its natural ids are kept and price_sk is null; product_sk is
  null too unless the product exists in dim_product. It also exempts any catalog price
  missing from the extract.
#}

with invoices as (

    select * from {{ ref('int_invoice__latest') }}

),

lines as (

    select
        i.invoice_id,
        i.status as invoice_status,
        i.invoice_created_at,
        i.invoice_date,
        i.currency,
        i.customer_id,
        i.subscription_id,
        unnest(from_json(i.lines, '["json"]')) as line
    from invoices as i

),

parsed as (

    select
        json_extract_string(line, '$.id') as invoice_line_id,
        invoice_id,
        invoice_status,
        invoice_created_at,
        invoice_date,
        currency,
        json_extract_string(line, '$.amount')::bigint as amount,
        coalesce(
            json_extract_string(line, '$.parent.subscription_item_details.proration'),
            json_extract_string(line, '$.parent.invoice_item_details.proration'),
            'false'
        )::boolean as is_proration,
        to_timestamp(json_extract_string(line, '$.period.start')::bigint) as period_start,
        to_timestamp(json_extract_string(line, '$.period.end')::bigint) as period_end,
        customer_id,
        subscription_id,
        json_extract_string(line, '$.pricing.price_details.price') as price_id,
        case
            when json_extract_string(line, '$.pricing.price_details.price') is not null
            then json_extract_string(line, '$.pricing.price_details.product')
        end as product_id
    from lines

),

dim_customer as (

    select customer_id as id, customer_sk as sk, valid_from, valid_to,
           min(valid_from) over (partition by customer_id) as first_from
    from {{ ref('dim_customer') }}

),

dim_subscription as (

    select subscription_id as id, subscription_sk as sk, valid_from, valid_to,
           min(valid_from) over (partition by subscription_id) as first_from
    from {{ ref('dim_subscription') }}

),

dim_price as (

    select price_id as id, price_sk as sk, valid_from, valid_to,
           min(valid_from) over (partition by price_id) as first_from
    from {{ ref('dim_price') }}

),

dim_product as (

    select product_id as id, product_sk as sk, valid_from, valid_to,
           min(valid_from) over (partition by product_id) as first_from
    from {{ ref('dim_product') }}

)

select
    p.invoice_line_id,
    p.invoice_id,
    p.invoice_status,
    p.invoice_created_at,
    p.invoice_date,
    p.currency,
    p.amount,
    p.is_proration,
    p.period_start,
    p.period_end,
    p.price_id,
    p.product_id,
    p.price_id is not null and not exists (
        select 1 from dim_price as x where x.id = p.price_id
    ) as is_adhoc_price,
    c.sk as customer_sk,
    s.sk as subscription_sk,
    pr.sk as price_sk,
    pd.sk as product_sk
from parsed as p
left join dim_customer as c
    on c.id = p.customer_id
    and ((c.valid_from <= p.invoice_created_at and p.invoice_created_at < coalesce(c.valid_to, 'infinity'::timestamptz))
        or (p.invoice_created_at < c.first_from and c.valid_from = c.first_from))
left join dim_subscription as s
    on s.id = p.subscription_id
    and ((s.valid_from <= p.invoice_created_at and p.invoice_created_at < coalesce(s.valid_to, 'infinity'::timestamptz))
        or (p.invoice_created_at < s.first_from and s.valid_from = s.first_from))
left join dim_price as pr
    on pr.id = p.price_id
    and ((pr.valid_from <= p.invoice_created_at and p.invoice_created_at < coalesce(pr.valid_to, 'infinity'::timestamptz))
        or (p.invoice_created_at < pr.first_from and pr.valid_from = pr.first_from))
left join dim_product as pd
    on pd.id = p.product_id
    and ((pd.valid_from <= p.invoice_created_at and p.invoice_created_at < coalesce(pd.valid_to, 'infinity'::timestamptz))
        or (p.invoice_created_at < pd.first_from and pd.valid_from = pd.first_from))
