{{ config(
    materialized='incremental',
    incremental_strategy='delete+insert',
    unique_key='product_id',
) }}

{{ scd2_from_changes('int_product__changes', 'product') }}
