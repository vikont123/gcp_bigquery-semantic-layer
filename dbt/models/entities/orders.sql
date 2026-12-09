{{
    config(
        materialized='table'
    )
}}

-- Customer orders (node grain: 1 row per order_id).
SELECT
    order_id,
    user_id,
    status,
    gender,
    num_of_item,
    created_at,
    shipped_at,
    delivered_at,
    returned_at
FROM {{ source('thelook_ecommerce', 'orders') }}
