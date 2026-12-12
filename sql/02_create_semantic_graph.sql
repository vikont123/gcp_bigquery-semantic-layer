-- =============================================================================
-- 02_create_semantic_graph.sql
-- Standalone BigQuery Console DDL for the native Semantic Property Graph.
-- Replace <YOUR_GCP_PROJECT> with your GCP project ID before running.
-- =============================================================================

CREATE OR REPLACE PROPERTY GRAPH `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.ecommerce_semantic_graph`
NODE TABLES (
  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.users` AS Users
    KEY (id)
    DEFAULT LABEL OPTIONS (
      description = "Registered e-commerce customers (conformed dimension joining Orders and Sessions)"
    )
    PROPERTIES (
      id OPTIONS (description = "Unique customer identifier"),
      age OPTIONS (description = "Customer age in years"),
      gender OPTIONS (description = "Customer gender code"),
      country OPTIONS (description = "Customer country", synonyms = ["nation", "market"]),
      state OPTIONS (description = "Customer state or region"),
      traffic_source OPTIONS (description = "Customer acquisition channel", synonyms = ["channel", "acquisition_source"]),
      created_at OPTIONS (description = "Account signup timestamp"),
      CASE
        WHEN age IS NULL THEN 'unknown'
        WHEN age < 25 THEN '<25'
        WHEN age < 35 THEN '25-34'
        WHEN age < 50 THEN '35-49'
        ELSE '50+'
      END AS age_group OPTIONS (description = "Customer age demographic bucket"),
      MEASURE(COUNT(id)) AS user_count OPTIONS (
        description = "Distinct registered customer count locked to the Users grain",
        synonyms = ["customers", "total_users", "customer_count"]
      ),
      MEASURE(AVG(age)) AS avg_user_age OPTIONS (
        description = "Average customer age locked to the Users grain"
      )
    ),

  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.orders` AS Orders
    KEY (order_id)
    DEFAULT LABEL OPTIONS (
      description = "Customer orders (1:N from Users, 1:N to OrderItems)"
    )
    PROPERTIES (
      order_id OPTIONS (description = "Unique order identifier"),
      user_id OPTIONS (description = "Ordering customer ID"),
      status OPTIONS (description = "Order lifecycle status"),
      num_of_item OPTIONS (description = "Count of items in this order"),
      created_at OPTIONS (description = "Order creation timestamp"),
      IF(status = 'Returned', 1, 0) AS is_returned OPTIONS (description = "1 if the order was returned, else 0"),
      IF(status = 'Cancelled', 1, 0) AS is_cancelled OPTIONS (description = "1 if the order was cancelled, else 0"),
      MEASURE(COUNT(order_id)) AS order_count OPTIONS (
        description = "Total order count locked to the Orders grain (immune to line-item fan-out and Sessions chasm trap)",
        synonyms = ["orders", "total_orders"]
      ),
      MEASURE(SUM(num_of_item)) AS total_ordered_units OPTIONS (
        description = "Total ordered units locked to the Orders grain",
        synonyms = ["units_ordered", "items_ordered"]
      ),
      MEASURE(AVG(IF(status = 'Returned', 1, 0))) AS order_return_rate OPTIONS (
        description = "Share of orders with status Returned (0.0 to 1.0)",
        synonyms = ["return_rate"]
      )
    ),

  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.order_items` AS OrderItems
    KEY (id)
    DEFAULT LABEL OPTIONS (
      description = "Individual order line items (fact root #1 for commerce analytics)"
    )
    PROPERTIES (
      id OPTIONS (description = "Unique order line-item identifier"),
      order_id OPTIONS (description = "Parent order ID"),
      product_id OPTIONS (description = "Purchased product ID"),
      status OPTIONS (description = "Line-item lifecycle status"),
      sale_price OPTIONS (description = "Line-item selling price in USD"),
      created_at OPTIONS (description = "Line-item creation timestamp"),
      IF(status NOT IN ('Cancelled', 'Returned'), sale_price, 0.0) AS net_sale_price OPTIONS (
        description = "Line-item revenue excluding Cancelled and Returned items"
      ),
      IF(status = 'Returned', 1, 0) AS is_returned OPTIONS (description = "1 if line item was returned, else 0"),
      MEASURE(COUNT(id)) AS line_item_count OPTIONS (
        description = "Total line items sold locked to the OrderItems grain",
        synonyms = ["items_sold", "units_sold"]
      ),
      MEASURE(SUM(sale_price)) AS gross_revenue OPTIONS (
        description = "Gross sales revenue in USD across all order line items",
        synonyms = ["revenue", "gmv", "gross_sales"]
      ),
      MEASURE(SUM(IF(status NOT IN ('Cancelled', 'Returned'), sale_price, 0.0))) AS net_revenue OPTIONS (
        description = "Net sales revenue in USD excluding Cancelled and Returned line items",
        synonyms = ["net_sales", "recognized_revenue"]
      ),
      MEASURE(SAFE_DIVIDE(AGG(net_revenue), AGG(gross_revenue))) AS net_revenue_ratio OPTIONS (
        description = "Derived measure: ratio of net revenue to gross revenue computed via sibling measures",
        synonyms = ["net_to_gross_ratio", "revenue_retention_rate"]
      ),
      MEASURE(AVG(sale_price)) AS avg_item_price OPTIONS (
        description = "Average line-item selling price in USD"
      ),
      MEASURE(AVG(IF(status = 'Returned', 1, 0))) AS item_return_rate OPTIONS (
        description = "Share of line items returned (0.0 to 1.0)"
      )
    ),

  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.products` AS Products
    KEY (id)
    DEFAULT LABEL OPTIONS (
      description = "Product catalog items stocked at fulfillment distribution centers"
    )
    PROPERTIES (
      id OPTIONS (description = "Unique product identifier"),
      distribution_center_id OPTIONS (description = "Fulfillment distribution center ID"),
      name OPTIONS (description = "Product display name"),
      brand OPTIONS (description = "Product brand"),
      category OPTIONS (description = "Product category"),
      department OPTIONS (description = "Product department (Men/Women)"),
      cost OPTIONS (description = "Wholesale product unit cost in USD"),
      retail_price OPTIONS (description = "Catalog retail price in USD"),
      retail_price - cost AS unit_margin OPTIONS (description = "Catalog unit gross margin (retail_price - cost) in USD"),
      MEASURE(COUNT(id)) AS product_count OPTIONS (
        description = "Distinct products count locked to the Products grain",
        synonyms = ["sku_count", "catalog_size"]
      ),
      MEASURE(SUM(retail_price)) AS total_catalog_retail_value OPTIONS (
        description = "Sum of catalog retail prices locked to the Products grain"
      ),
      MEASURE(SUM(cost)) AS total_catalog_cost_value OPTIONS (
        description = "Sum of wholesale product costs locked to the Products grain"
      ),
      MEASURE(AVG(retail_price)) AS avg_catalog_retail_price OPTIONS (
        description = "Average catalog retail price locked to the Products grain"
      ),
      MEASURE(
        SAFE_DIVIDE(
          AGG(total_catalog_retail_value) - AGG(total_catalog_cost_value),
          AGG(total_catalog_retail_value)
        )
      ) AS catalog_margin_pct OPTIONS (
        description = "Derived measure: catalog gross margin fraction (0.0 to 1.0; multiply by 100 for %) built over sibling retail and cost measures via AGG()",
        synonyms = ["gross_margin_pct", "margin_rate"]
      )
    ),

  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.distribution_centers` AS DistributionCenters
    KEY (id)
    DEFAULT LABEL OPTIONS (
      description = "US fulfillment distribution centers"
    )
    PROPERTIES (
      id OPTIONS (description = "Unique distribution center identifier"),
      name OPTIONS (description = "Distribution center hub name", synonyms = ["warehouse", "hub"]),
      MEASURE(COUNT(id)) AS distribution_center_count OPTIONS (
        description = "Distinct distribution centers count"
      )
    ),

  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.sessions` AS Sessions
    KEY (session_id)
    DEFAULT LABEL OPTIONS (
      description = "Authenticated web browsing sessions (fact root #2, independent branch from Orders)"
    )
    PROPERTIES (
      session_id OPTIONS (description = "Unique session identifier"),
      user_id OPTIONS (description = "Authenticated customer ID"),
      traffic_source OPTIONS (description = "Session acquisition source"),
      browser OPTIONS (description = "Web browser"),
      session_start_at OPTIONS (description = "Session start timestamp"),
      event_count OPTIONS (description = "Clickstream event count in this session"),
      duration_seconds OPTIONS (description = "Session duration in seconds"),
      purchase_events OPTIONS (description = "Purchase events recorded in this session"),
      MEASURE(COUNT(session_id)) AS session_count OPTIONS (
        description = "Total authenticated web sessions locked to the Sessions grain (immune to Orders chasm trap)",
        synonyms = ["sessions", "visits"]
      ),
      MEASURE(SUM(event_count)) AS total_session_events OPTIONS (
        description = "Total clickstream events across authenticated sessions locked to the Sessions grain"
      ),
      MEASURE(AVG(duration_seconds)) AS avg_session_duration_sec OPTIONS (
        description = "Average session duration in seconds locked to the Sessions grain"
      )
    )
)
-- Edges follow natural domain reading order (e.g., Users -> Orders).
-- GRAPH_EXPAND automatically infers upward N:1 traversal from key cardinality regardless of SOURCE/DESTINATION direction.
EDGE TABLES (
  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.orders` AS UserPlacedOrder
    KEY (order_id)
    SOURCE KEY (user_id) REFERENCES Users (id)
    DESTINATION KEY (order_id) REFERENCES Orders (order_id)
    DEFAULT LABEL OPTIONS (description = "Customer placed an order")
    NO PROPERTIES,

  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.order_items` AS OrderContainsItem
    KEY (id)
    SOURCE KEY (order_id) REFERENCES Orders (order_id)
    DESTINATION KEY (id) REFERENCES OrderItems (id)
    DEFAULT LABEL OPTIONS (description = "Order contains a line item")
    NO PROPERTIES,

  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.order_items` AS ItemOfProduct
    KEY (id)
    SOURCE KEY (id) REFERENCES OrderItems (id)
    DESTINATION KEY (product_id) REFERENCES Products (id)
    DEFAULT LABEL OPTIONS (description = "Order line item references a catalog product")
    NO PROPERTIES,

  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.products` AS ProductStoredAt
    KEY (id)
    SOURCE KEY (id) REFERENCES Products (id)
    DESTINATION KEY (distribution_center_id) REFERENCES DistributionCenters (id)
    DEFAULT LABEL OPTIONS (description = "Product is fulfilled from a distribution center")
    NO PROPERTIES,

  `<YOUR_GCP_PROJECT>.ecommerce_semantic_demo.sessions` AS UserHadSession
    KEY (session_id)
    SOURCE KEY (user_id) REFERENCES Users (id)
    DESTINATION KEY (session_id) REFERENCES Sessions (session_id)
    DEFAULT LABEL OPTIONS (description = "Customer initiated an authenticated web session")
    NO PROPERTIES
);
