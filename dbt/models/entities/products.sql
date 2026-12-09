{{
    config(
        materialized='table'
    )
}}

-- Product catalog (node grain: 1 row per product id).
SELECT
    id,
    distribution_center_id,
    name,
    brand,
    category,
    department,
    cost,
    retail_price
FROM {{ source('thelook_ecommerce', 'products') }}
