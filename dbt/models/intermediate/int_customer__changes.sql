{{ stripe_change_stream('customer', {
    'email': '$.email',
    'name': '$.name',
    'phone': '$.phone',
    'address_line1': '$.address.line1',
    'address_city': '$.address.city',
    'address_postal_code': '$.address.postal_code',
    'address_country': '$.address.country',
    'currency': '$.currency',
    'delinquent': '$.delinquent::boolean',
}) }}
