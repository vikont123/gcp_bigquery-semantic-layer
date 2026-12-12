-- =============================================================================
-- 04_join_pruning_proof.sql
-- Verify PRIMARY KEY / FOREIGN KEY (...) NOT ENFORCED Join Pruning in BigQuery's
-- Execution Graph, start_node reachability, and zero-scan schema introspection.
--
-- Why pruning works on GRAPH_EXPAND:
--   GRAPH_EXPAND expands into LEFT OUTER JOINs along N:1 edges. Declaring
--   PRIMARY KEY (...) NOT ENFORCED on parent tables guarantees uniqueness on the
--   right side of each LEFT JOIN, allowing BigQuery to eliminate unused parent
--   table scans completely (while FOREIGN KEY NOT ENFORCED aids INNER JOIN
--   elimination and cardinality-aware join reordering across general SQL).
--
-- Tip: Disable "Use cached results" in BigQuery Console > Query Settings, run
-- each query, then open Job Information -> Execution Graph to verify READs!
-- Replace <YOUR_GCP_PROJECT> with your GCP project ID before running.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 4A. 1 OF 6 TABLES READ — OrderItems Revenue Only
-- Even though start_node => "OrderItems" connects 5 tables, PRIMARY KEY
-- NOT ENFORCED lets BigQuery prune orders, users, products,
-- distribution_centers, and sessions.
-- Expected Execution Graph READs: ONLY `order_items` (4.53 MiB with net_revenue;
-- 2.76 MiB for gross_revenue + line_item_count only).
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
-- Expected Execution Graph READs: ONLY `orders` and `users` (5.80 MiB with
-- return_rate; 4.57 MiB without return_rate).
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
-- 4C. 3 OF 6 TABLES READ — Revenue Only by Distribution Center
-- Notice OrderItems -> Products -> DistributionCenters bypasses Orders!
-- Expected Execution Graph READs: ONLY `order_items`, `products`,
-- `distribution_centers` (4.59 MiB). `orders`, `users`, and `sessions` pruned!
-- -----------------------------------------------------------------------------
SELECT
  DistributionCenters_name,
  AGG(OrderItems_line_item_count) AS line_item_count,
  ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue
FROM GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "OrderItems"
)
GROUP BY DistributionCenters_name
ORDER BY gross_revenue DESC;


-- -----------------------------------------------------------------------------
-- 4D. 4 OF 6 TABLES READ — Orders & Revenue by Distribution Center
-- Adding AGG(Orders_order_count) pulls in `orders`, while `users` and
-- `sessions` stay pruned.
-- Expected Execution Graph READs: `order_items`, `orders`, `products`,
-- `distribution_centers` (6.92 MiB).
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
-- 4E. START_NODE REACHABILITY LESSON — Sold Products vs Full Catalog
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


-- -----------------------------------------------------------------------------
-- 4F. ZERO-SCAN SCHEMA INTROSPECTION & DIMENSION INSPECTION (AI / BI HELPERS)
-- 1) BQ.SHOW_GRAPH_EXPAND_SCHEMA returns the flattened JSON schema (including
--    is_measure, description, and synonyms) without scanning any table.
-- 2) SELECT * EXCEPT(<measure_cols>) lets you inspect raw dimension rows safely.
-- -----------------------------------------------------------------------------
DECLARE expanded_schema STRING;
CALL BQ.SHOW_GRAPH_EXPAND_SCHEMA(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  "OrderItems",
  TRUE,
  expanded_schema
);
SELECT expanded_schema;

SELECT * EXCEPT (Users_user_count, Users_avg_user_age)
FROM GRAPH_EXPAND(
  "<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph",
  start_node => "Users"
)
LIMIT 5;
