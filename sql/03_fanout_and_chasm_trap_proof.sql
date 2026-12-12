-- =============================================================================
-- 03_fanout_and_chasm_trap_proof.sql
-- Side-by-side proof in BigQuery Console:
--   Part A: Nested 1:N Fan-Out (Orders -> OrderItems -> Products -> DistributionCenters)
--   Part B: Chasm Trap (Users -> Orders + Users -> Sessions)
-- Tip: Disable "Use cached results" in BigQuery Console > Query Settings.
-- Replace <YOUR_GCP_PROJECT> with your GCP project ID before running.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 3A. BROKEN NAIVE LEFT JOIN — Nested 1:N Fan-Out Inflation
-- Joining Orders -> OrderItems -> Products -> DistributionCenters duplicates
-- every multi-item order once per line item (37,260 multi-item orders).
-- Global total: even without GROUP BY dc.name, joining down to warehouses
-- inflates order_count from 125,107 -> 180,929 (+44.6%) and
-- ordered_units from 180,929 -> 342,229 (+89.2%) silently!
-- -----------------------------------------------------------------------------
SELECT
  COUNT(o.order_id) AS inflated_order_count,
  SUM(o.num_of_item) AS inflated_ordered_units,
  COUNT(oi.id) AS line_item_count,
  ROUND(SUM(oi.sale_price), 2) AS gross_revenue,
  ROUND(SUM(p.retail_price), 2) AS inflated_catalog_retail_sum
FROM `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.orders` AS o
LEFT JOIN `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.order_items` AS oi
  ON o.order_id = oi.order_id
LEFT JOIN `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.products` AS p
  ON oi.product_id = p.id
LEFT JOIN `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.distribution_centers` AS dc
  ON p.distribution_center_id = dc.id;


-- -----------------------------------------------------------------------------
-- 3B. ACCURATE GRAPH_EXPAND + AGG() — Nested 1:N Fan-Out Solved
-- Every measure stays locked to its defining node's primary KEY automatically,
-- even across a 4-hop join spanning OrderItems, Orders, Products, and
-- DistributionCenters.
-- -----------------------------------------------------------------------------
SELECT
  AGG(Orders_order_count) AS accurate_order_count,
  AGG(Orders_total_ordered_units) AS accurate_ordered_units,
  AGG(OrderItems_line_item_count) AS line_item_count,
  ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue,
  ROUND(AGG(OrderItems_net_revenue), 2) AS net_revenue,
  ROUND(
    SAFE_DIVIDE(AGG(OrderItems_gross_revenue), AGG(Orders_order_count)),
    2
  ) AS average_order_value,
  AGG(Products_product_count) AS sold_product_count,
  ROUND(AGG(Products_catalog_margin_pct) * 100, 2) AS catalog_margin_pct,
  AGG(DistributionCenters_distribution_center_count) AS distribution_center_count
FROM GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "OrderItems"
);


-- -----------------------------------------------------------------------------
-- 3C. BROKEN NAIVE LEFT JOIN — Chasm Trap (Users -> Orders + Users -> Sessions)
-- 30,170 users have BOTH >1 order AND >1 session. Joining both 1:N branches
-- directly onto Users creates a Cartesian explosion (388,574 rows), inflating
-- orders, units, sessions, and events by 2x-3x!
-- -----------------------------------------------------------------------------
SELECT
  COUNT(*) AS exploded_row_count,
  COUNT(u.id) AS inflated_user_count,
  COUNT(o.order_id) AS inflated_order_count,
  SUM(o.num_of_item) AS inflated_ordered_units,
  COUNT(s.session_id) AS inflated_session_count,
  SUM(s.event_count) AS inflated_session_events
FROM `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.users` AS u
LEFT JOIN `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.orders` AS o
  ON u.id = o.user_id
LEFT JOIN `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.sessions` AS s
  ON u.id = s.user_id;


-- -----------------------------------------------------------------------------
-- 3D. ACCURATE GRAPH_EXPAND + AGG() — Chasm Trap Solved (Pattern 1: Direct Join)
-- Even when joining the two fact roots (OrderItems and Sessions) directly on
-- Users_id, BigQuery's AGG() evaluates each MEASURE once per defining KEY!
-- -----------------------------------------------------------------------------
SELECT
  c.Users_traffic_source AS acquisition_channel,
  AGG(c.Users_user_count) AS active_buyers,
  AGG(c.Orders_order_count) AS order_count,
  AGG(c.Orders_total_ordered_units) AS ordered_units,
  ROUND(AGG(c.OrderItems_gross_revenue), 2) AS gross_revenue,
  AGG(s.Sessions_session_count) AS session_count,
  AGG(s.Sessions_total_session_events) AS session_events,
  ROUND(
    SAFE_DIVIDE(AGG(c.Orders_order_count), AGG(s.Sessions_session_count)),
    4
  ) AS orders_per_session
FROM GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "OrderItems"
) AS c
JOIN GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "Sessions"
) AS s
  ON c.Users_id = s.Users_id
GROUP BY acquisition_channel
ORDER BY gross_revenue DESC;


-- -----------------------------------------------------------------------------
-- 3E. ACCURATE GRAPH_EXPAND + AGG() — Chasm Trap Solved (Pattern 2: Conformed CTEs)
-- Adding start_node => "Users" preserves all 100,000 registered users
-- (including the 19,960 users who never placed an order) for true buyer
-- conversion rates per acquisition channel.
-- -----------------------------------------------------------------------------
WITH all_users AS (
  SELECT
    Users_traffic_source AS acquisition_channel,
    AGG(Users_user_count) AS registered_users,
    ROUND(AGG(Users_avg_user_age), 1) AS avg_user_age
  FROM GRAPH_EXPAND(
    "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
    start_node => "Users"
  )
  GROUP BY acquisition_channel
),
commerce AS (
  SELECT
    Users_traffic_source AS acquisition_channel,
    AGG(Users_user_count) AS active_buyers,
    AGG(Orders_order_count) AS order_count,
    ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue,
    ROUND(AGG(OrderItems_net_revenue), 2) AS net_revenue
  FROM GRAPH_EXPAND(
    "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
    start_node => "OrderItems"
  )
  GROUP BY acquisition_channel
),
engagement AS (
  SELECT
    Users_traffic_source AS acquisition_channel,
    AGG(Sessions_session_count) AS session_count,
    AGG(Sessions_total_session_events) AS session_events,
    ROUND(AGG(Sessions_avg_session_duration_sec), 1) AS avg_session_duration_sec
  FROM GRAPH_EXPAND(
    "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
    start_node => "Sessions"
  )
  GROUP BY acquisition_channel
)
SELECT
  u.acquisition_channel,
  u.registered_users,
  c.active_buyers,
  ROUND(SAFE_DIVIDE(c.active_buyers, u.registered_users) * 100, 2) AS buyer_conversion_pct,
  c.order_count,
  c.gross_revenue,
  c.net_revenue,
  e.session_count,
  e.session_events,
  e.avg_session_duration_sec
FROM all_users AS u
LEFT JOIN commerce AS c USING (acquisition_channel)
LEFT JOIN engagement AS e USING (acquisition_channel)
ORDER BY c.gross_revenue DESC;
