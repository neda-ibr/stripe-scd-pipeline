-- Every catalog (non ad-hoc) line must have a price_sk and, with it, a product_sk.
select
    invoice_line_id,
    invoice_id
from {{ ref('fct_invoice_line') }}
where not is_adhoc_price
    and price_id is not null
    and (price_sk is null or product_sk is null)
