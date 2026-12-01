{# primary_price_id and quantity come from the first subscription item; item_count is
   Stripe's own total_count of the items list. #}
{{ stripe_change_stream('subscription', {
    'customer_id': '$.customer',
    'status': '$.status',
    'primary_price_id': '$.items.data[0].price.id',
    'item_count': '$.items.total_count::integer',
    'quantity': '$.items.data[0].quantity::integer',
    'cancel_at_period_end': '$.cancel_at_period_end::boolean',
    'canceled_at': '$.canceled_at::epoch',
}) }}
