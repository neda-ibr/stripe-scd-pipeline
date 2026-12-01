-- Line amounts per invoice must add up to the invoice subtotal. Returns offending invoices.
select
    i.invoice_id,
    i.subtotal,
    sum(f.amount) as lines_amount
from {{ ref('int_invoice__latest') }} as i
left join {{ ref('fct_invoice_line') }} as f using (invoice_id)
group by i.invoice_id, i.subtotal
having coalesce(sum(f.amount), 0) != i.subtotal
