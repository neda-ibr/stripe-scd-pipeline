{{ stripe_change_stream('price', {
    'product_id': '$.product',
    'nickname': '$.nickname',
    'unit_amount': '$.unit_amount::bigint',
    'currency': '$.currency',
    'recurring_interval': '$.recurring.interval',
    'active': '$.active::boolean',
}) }}
