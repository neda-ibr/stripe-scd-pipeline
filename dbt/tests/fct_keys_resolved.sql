-- Every non-null customer_id / subscription_id on an invoice must have found a dimension
-- version (the as-of join falls back to the id's earliest version). Returns offending lines.
select
    f.invoice_line_id,
    f.invoice_id
from {{ ref('fct_invoice_line') }} as f
join {{ ref('int_invoice__latest') }} as i using (invoice_id)
where (i.customer_id is not null and f.customer_sk is null)
    or (i.subscription_id is not null and f.subscription_sk is null)
