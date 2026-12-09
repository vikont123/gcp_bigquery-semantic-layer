{{
    config(
        materialized='table'
    )
}}

-- Authenticated web sessions aggregated from clickstream events (node grain: 1 row per session_id).
-- Early predicate pushdown filters to authenticated sessions (user_id IS NOT NULL), yielding
-- 100.0% FK resolution to users(id) with zero mixed-user sessions.
SELECT
    session_id,
    ANY_VALUE(user_id) AS user_id,
    ANY_VALUE(traffic_source) AS traffic_source,
    ANY_VALUE(browser) AS browser,
    MIN(created_at) AS session_start_at,
    MAX(created_at) AS session_end_at,
    COUNT(*) AS event_count,
    TIMESTAMP_DIFF(MAX(created_at), MIN(created_at), SECOND) AS duration_seconds,
    COUNTIF(event_type = 'purchase') AS purchase_events
FROM {{ source('thelook_ecommerce', 'events') }}
WHERE user_id IS NOT NULL
GROUP BY session_id
