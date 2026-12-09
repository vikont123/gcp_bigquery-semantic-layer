{{
    config(
        materialized='table'
    )
}}

-- Registered customers (node grain: 1 row per user_id).
-- Column-pruned to exclude raw PII (email, street_address) and unused GEOGRAPHY.
SELECT
    id,
    age,
    gender,
    country,
    state,
    traffic_source,
    created_at
FROM {{ source('thelook_ecommerce', 'users') }}
