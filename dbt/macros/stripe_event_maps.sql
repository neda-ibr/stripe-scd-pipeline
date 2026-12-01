{# Allow-list of Stripe event types the pipeline models: type -> [entity, type_rank].
   Must equal EVENT_TYPES in src/stripe_scd/extract.py (tests/test_event_maps.py checks).
   Anything else maps to null and is dropped in staging. type_rank orders events that
   share a created second. #}
{% macro stripe_event_types() -%}
{{ return({
    'customer.created': ['customer', 0],
    'customer.updated': ['customer', 1],
    'customer.deleted': ['customer', 5],
    'product.created': ['product', 0],
    'product.updated': ['product', 1],
    'product.deleted': ['product', 5],
    'price.created': ['price', 0],
    'price.updated': ['price', 1],
    'price.deleted': ['price', 5],
    'customer.subscription.created': ['subscription', 0],
    'customer.subscription.updated': ['subscription', 1],
    'customer.subscription.deleted': ['subscription', 5],
    'invoice.created': ['invoice', 0],
    'invoice.updated': ['invoice', 1],
    'invoice.finalized': ['invoice', 2],
    'invoice.paid': ['invoice', 4],
    'invoice.payment_failed': ['invoice', 3],
    'invoice.voided': ['invoice', 4],
    'invoice.marked_uncollectible': ['invoice', 4],
}) }}
{%- endmacro %}

{% macro stripe_event_entity(type_col) -%}
case {{ type_col }}
{%- for t, v in stripe_event_types().items() %}
    when '{{ t }}' then '{{ v[0] }}'
{%- endfor %}
end
{%- endmacro %}

{% macro stripe_event_type_rank(type_col) -%}
case {{ type_col }}
{%- for t, v in stripe_event_types().items() %}
    when '{{ t }}' then {{ v[1] }}
{%- endfor %}
end
{%- endmacro %}
