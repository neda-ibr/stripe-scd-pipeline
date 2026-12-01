{{ stripe_change_stream('product', {
    'name': '$.name',
    'description': '$.description',
    'active': '$.active::boolean',
}) }}
