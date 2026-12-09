-- =============================================================================
-- 01_create_node_tables.sql
-- Standalone BigQuery Console setup (no dbt required).
-- Replace <YOUR_GCP_PROJECT> with your GCP project ID before running.
-- Creates dataset ecommerce_semantic_demo (US) and 6 normalized node tables
-- with PRIMARY KEY / FOREIGN KEY (...) NOT ENFORCED constraints for join pruning.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo`
OPTIONS (
  location = 'US',
  description = 'BigQuery native Semantic Layer demo using Property Graph, MEASURE(), GRAPH_EXPAND, AGG(), and PK/FK NOT ENFORCED'
);

-- 1. Distribution Centers (10 rows)
CREATE OR REPLACE TABLE `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.distribution_centers` (
  id INT64,
  name STRING,
  latitude FLOAT64,
  longitude FLOAT64,
  PRIMARY KEY (id) NOT ENFORCED
) AS
SELECT
  id,
  name,
  latitude,
  longitude
FROM `bigquery-public-data.thelook_ecommerce.distribution_centers`;

-- 2. Users (100,000 rows; raw PII & GEOGRAPHY pruned)
CREATE OR REPLACE TABLE `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.users` (
  id INT64,
  age INT64,
  gender STRING,
  country STRING,
  state STRING,
  traffic_source STRING,
  created_at TIMESTAMP,
  PRIMARY KEY (id) NOT ENFORCED
) AS
SELECT
  id,
  age,
  gender,
  country,
  state,
  traffic_source,
  created_at
FROM `bigquery-public-data.thelook_ecommerce.users`;

-- 3. Products (29,120 rows; FK -> distribution_centers)
CREATE OR REPLACE TABLE `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.products` (
  id INT64,
  distribution_center_id INT64,
  name STRING,
  brand STRING,
  category STRING,
  department STRING,
  cost FLOAT64,
  retail_price FLOAT64,
  PRIMARY KEY (id) NOT ENFORCED,
  FOREIGN KEY (distribution_center_id)
    REFERENCES `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.distribution_centers` (id) NOT ENFORCED
) AS
SELECT
  id,
  distribution_center_id,
  name,
  brand,
  category,
  department,
  cost,
  retail_price
FROM `bigquery-public-data.thelook_ecommerce.products`;

-- 4. Orders (125,107 rows; FK -> users)
CREATE OR REPLACE TABLE `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.orders` (
  order_id INT64,
  user_id INT64,
  status STRING,
  gender STRING,
  num_of_item INT64,
  created_at TIMESTAMP,
  shipped_at TIMESTAMP,
  delivered_at TIMESTAMP,
  returned_at TIMESTAMP,
  PRIMARY KEY (order_id) NOT ENFORCED,
  FOREIGN KEY (user_id)
    REFERENCES `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.users` (id) NOT ENFORCED
) AS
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
FROM `bigquery-public-data.thelook_ecommerce.orders`;

-- 5. Order Items (180,929 rows; FKs -> orders, products)
CREATE OR REPLACE TABLE `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.order_items` (
  id INT64,
  order_id INT64,
  product_id INT64,
  status STRING,
  sale_price FLOAT64,
  created_at TIMESTAMP,
  shipped_at TIMESTAMP,
  delivered_at TIMESTAMP,
  returned_at TIMESTAMP,
  PRIMARY KEY (id) NOT ENFORCED,
  FOREIGN KEY (order_id)
    REFERENCES `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.orders` (order_id) NOT ENFORCED,
  FOREIGN KEY (product_id)
    REFERENCES `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.products` (id) NOT ENFORCED
) AS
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
FROM `bigquery-public-data.thelook_ecommerce.order_items`;

-- 6. Authenticated Web Sessions (180,929 rows aggregated from events; FK -> users)
CREATE OR REPLACE TABLE `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.sessions` (
  session_id STRING,
  user_id INT64,
  traffic_source STRING,
  browser STRING,
  session_start_at TIMESTAMP,
  session_end_at TIMESTAMP,
  event_count INT64,
  duration_seconds INT64,
  purchase_events INT64,
  PRIMARY KEY (session_id) NOT ENFORCED,
  FOREIGN KEY (user_id)
    REFERENCES `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.users` (id) NOT ENFORCED
) AS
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
FROM `bigquery-public-data.thelook_ecommerce.events`
WHERE user_id IS NOT NULL
GROUP BY session_id;
