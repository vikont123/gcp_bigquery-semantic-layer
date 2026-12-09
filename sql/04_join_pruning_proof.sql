-- =============================================================================
-- 04_join_pruning_proof.sql
-- Verify PRIMARY KEY / FOREIGN KEY (...) NOT ENFORCED Join Pruning in BigQuery's
-- Execution Graph.
-- Disable "Use cached results" in BigQuery Console > Query Settings, run each
-- query, then open Job Information -> Execution Graph to count the READ tables!
-- Replace <YOUR_GCP_PROJECT> with your GCP project ID before running.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 4A. 1 OF 6 TABLES READ — OrderItems Revenue Only
-- Even though the semantic graph declares 6 tables (and start_node => "OrderItems"
-- connects 5 of them), BigQuery uses the declared FK NOT ENFORCED constraints
-- to prune orders, users, products, distribution_centers, and sessions.
-- Expected Execution Graph READs: ONLY `order_items` (4.53 MiB).
-- -----------------------------------------------------------------------------
SELECT
  AGG(OrderItems_line_item_count) AS line_item_count,
  ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue,
  ROUND(AGG(OrderItems_net_revenue), 2) AS net_revenue
FROM GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "OrderItems"
);


-- -----------------------------------------------------------------------------
-- 4B. 2 OF 6 TABLES READ — Orders by Customer Country
-- Expected Execution Graph READs: ONLY `orders` and `users` (5.80 MiB).
-- `order_items`, `products`, `distribution_centers`, and `sessions` are pruned.
-- -----------------------------------------------------------------------------
SELECT
  Users_country,
  AGG(Orders_order_count) AS order_count,
  AGG(Orders_total_ordered_units) AS ordered_units,
  ROUND(AGG(Orders_order_return_rate) * 100, 2) AS order_return_rate_pct
FROM GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "Orders"
)
GROUP BY Users_country
ORDER BY order_count DESC
LIMIT 10;


-- -----------------------------------------------------------------------------
-- 4C. 4 OF 6 TABLES READ — Orders & Revenue by Distribution Center
-- Expected Execution Graph READs: `order_items`, `orders`, `products`,
-- `distribution_centers` (`users` and `sessions` are pruned!).
-- -----------------------------------------------------------------------------
SELECT
  DistributionCenters_name,
  AGG(Orders_order_count) AS order_count,
  AGG(OrderItems_line_item_count) AS line_item_count,
  ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue,
  ROUND(
    SAFE_DIVIDE(AGG(OrderItems_gross_revenue), AGG(Orders_order_count)),
    2
  ) AS avg_order_value
FROM GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "OrderItems"
)
GROUP BY DistributionCenters_name
ORDER BY gross_revenue DESC;


-- -----------------------------------------------------------------------------
-- 4D. START_NODE REACHABILITY LESSON — Sold Products vs Full Catalog
-- Comparing start_node => "OrderItems" (29,060 sold products) vs
-- start_node => "Products" (all 29,120 catalog products, including 60 with 0 sales).
-- -----------------------------------------------------------------------------
SELECT
  'start_node => OrderItems (sold products only)' AS view_scope,
  AGG(Products_product_count) AS product_count,
  ROUND(AGG(Products_avg_catalog_retail_price), 2) AS avg_retail_price,
  ROUND(AGG(Products_catalog_margin_pct) * 100, 2) AS catalog_margin_pct
FROM GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "OrderItems"
)
UNION ALL
SELECT
  'start_node => Products (full catalog)' AS view_scope,
  AGG(Products_product_count) AS product_count,
  ROUND(AGG(Products_avg_catalog_retail_price), 2) AS avg_retail_price,
  ROUND(AGG(Products_catalog_margin_pct) * 100, 2) AS catalog_margin_pct
FROM GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "Products"
);
