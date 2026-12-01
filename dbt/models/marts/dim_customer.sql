{{ config(
    materialized='incremental',
    incremental_strategy='delete+insert',
    unique_key='customer_id',
) }}

{{ scd2_from_changes('int_customer__changes', 'customer') }}
