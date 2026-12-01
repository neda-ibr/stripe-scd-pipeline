{{ config(
    materialized='incremental',
    incremental_strategy='delete+insert',
    unique_key='subscription_id',
) }}

{{ scd2_from_changes('int_subscription__changes', 'subscription') }}
