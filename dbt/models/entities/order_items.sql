{{
    config(
        materialized='table'
    )
}}

-- Order line items (node grain: 1 row per order_item id).
-- Redundant user_id and inventory_item_id columns are omitted (0 mismatches verified
-- against orders.user_id and products.id) to keep the semantic graph strictly acyclic.
SELECT
    id,
    order_id,
    product_id,
    status,
    sale_price,
    created_at,
    shipped_at,
    delivered_at,
    returned_at
FROM {{ source('thelook_ecommerce', 'order_items') }}
