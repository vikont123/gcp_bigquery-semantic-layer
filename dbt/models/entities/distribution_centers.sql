{{
    config(
        materialized='table'
    )
}}

-- Fulfillment distribution centers (node grain: 1 row per distribution_center id).
SELECT
    id,
    name,
    latitude,
    longitude
FROM {{ source('thelook_ecommerce', 'distribution_centers') }}
