# Building a Native Semantic Layer in BigQuery

![Native Semantic Layer in BigQuery](assets/hero_bigquery_semantic_layer.jpg)

A fully reproducible, live-verified companion repository and technical deep-dive showing how to build a **native Semantic Layer directly inside Google BigQuery** using:

- **`CREATE PROPERTY GRAPH`** with grain-locked and derived **`MEASURE(...)`** definitions
- **`GRAPH_EXPAND()`** + **`AGG()`** to eliminate nested 1:N fan-out and Chasm Trap overcounting
- **`PRIMARY KEY / FOREIGN KEY (...) NOT ENFORCED`** table contracts for automatic Execution Graph **join pruning**
- A **15-line custom `dbt-bigquery` materialization** (`semantic_graph`) backed by automated uniqueness and referential integrity tests
- A **thin Python Semantic Query Builder** using stateless `@parameters` and **Short Query Mode** (`JOB_CREATION_OPTIONAL`)

Built on the public `bigquery-public-data.thelook_ecommerce` dataset so anyone can run every query, test, and benchmark in their own GCP project.

> **Read the full article (Google Cloud Community on Medium):** [Stop Duplicating Metrics: Building a Native Semantic Layer Inside BigQuery](https://medium.com/google-cloud/stop-duplicating-metrics-building-a-native-semantic-layer-inside-bigquery-19ebba19bab8)
> **Run it on your machine:** Follow [`SETUP.md`](SETUP.md) for a step-by-step local walkthrough.

---

## Semantic Graph Topology

![BigQuery Semantic Property Graph Topology](assets/semantic_graph_topology.jpg)

The demo models **6 normalized entity tables** and **5 structural edges** into an acyclic property graph with **two `GRAPH_EXPAND` fact roots** (`OrderItems` and `Sessions`) meeting at the shared conformed dimension `Users`:

- **Nested 1:N Fan-Out Chain (5 nodes via `start_node => "OrderItems"`):** `OrderItems → Orders → Users` and `OrderItems → Products → DistributionCenters`
- **Chasm Trap Junction (`Users`):** `Users → Orders (1:N)` alongside `Users → Sessions (1:N)` — 30,170 customers have both >1 order and >1 session, exploding a naive `LEFT JOIN` to 388,574 rows

---

## Verified Live Benchmark Highlights (`use_query_cache=False`)

Every metric, byte count, and Execution Graph table read in this repository was measured live against BigQuery with result caching disabled (`use_query_cache=False`, December 2026 snapshot of `bigquery-public-data.thelook_ecommerce`):

### 1. Eliminating Silent Overcounting (5/5 Ground-Truth Parity Assertions Passed)

| Scenario | Metric | True Value / `GRAPH_EXPAND + AGG()` | Naive `LEFT JOIN` | Naive Error |
| :--- | :--- | ---: | ---: | ---: |
| **Nested 1:N Fan-Out** (`Orders → OrderItems → Products → DC`) | Order Count | `125,107` | `180,929` | **+44.62%** |
| **Nested 1:N Fan-Out** (`Orders → OrderItems → Products → DC`) | Ordered Units | `180,929` | `342,229` | **+89.15%** |
| **Chasm Trap** (`Users → Orders + Users → Sessions`) | Order Count | `125,107` | `368,614` | **+194.64%** |
| **Chasm Trap** (`Users → Orders + Users → Sessions`) | Ordered Units | `180,929` | `613,559` | **+239.12%** |
| **Chasm Trap** (`Users → Orders + Users → Sessions`) | Session Count | `180,929` | `368,614` | **+103.73%** |
| **Chasm Trap** (`Users → Orders + Users → Sessions`) | Session Events | `1,295,463` | `2,640,158` | **+103.80%** |

![Naive LEFT JOIN vs GRAPH_EXPAND + AGG()](assets/fanout_chasm_trap_vs_agg.jpg)

### 2. Controlled A/B Proof of `PK / FK NOT ENFORCED` Join Pruning

Running the exact same `OrderItems` revenue query (`start_node => "OrderItems"`) on the 6-table graph:

| Configuration | Execution Graph Tables | Bytes Scanned | Slot ms | Savings |
| :--- | :--- | ---: | ---: | ---: |
| **Without PK/FK constraints** (public tables) | **5 / 6 joined** (`order_items`, `orders`, `products`, `users`, `distribution_centers` — 4 visual READ cards*) | `8.64 MiB` | `179 ms` | baseline |
| **With PK/FK `NOT ENFORCED`** (`dbt` contracts) | **1 / 6 read** (`order_items` only — 4 `LEFT OUTER JOIN`s pruned) | `2.76 MiB` | `123 ms` | **-68.0% bytes** |

*\*BigQuery collapses `distribution_centers` into the 4th `READ` node as `(1 similar table omitted)`.*

![BigQuery Console Execution Graph — Live A/B Join Pruning Proof](assets/execution_graph_ab_proof.png)

Across query scopes on the constrained graph (why it works: `GRAPH_EXPAND` compiles to `LEFT OUTER JOIN`s, so `PRIMARY KEY NOT ENFORCED` guarantees right-side uniqueness to prune unused parent tables, while `FOREIGN KEY NOT ENFORCED` aids `INNER JOIN` elimination and join reordering):
- **Revenue only** (`start_node => "OrderItems"`): **1 / 6 tables read** (`2.76 MiB`)
- **Orders by Country** (`start_node => "Orders"`): **2 / 6 tables read** (`4.57 MiB`)
- **Revenue only by Distribution Center** (`start_node => "OrderItems"`, bypasses `orders`): **3 / 6 tables read** (`4.59 MiB`)
- **Orders & Revenue by Distribution Center** (`start_node => "OrderItems"`): **4 / 6 tables read** (`6.92 MiB`)

### 3. Additional Measured Findings

- **Chasm Trap Performance (`Conformed CTEs` vs `Direct Multi-Root Join`):** Both return 100% identical, grain-locked results, but pre-aggregating per fact root in CTEs used **1,556 slot ms** (2,287 ms wall time) vs **6,754 slot ms** (5,168 ms wall time) for a row-level direct join (**4.3× lower slot compute**).
- **Short Query Mode (`JOB_CREATION_OPTIONAL`):** Parameterized `GRAPH_EXPAND` query dropped from **2,429 ms** (`JOB_CREATION_REQUIRED`) to **1,599 ms** (`-34.2%`, with `job_id=None`).

---

## Repository Structure

```text
.
├── README.md                              # Project overview & verified highlights
├── SETUP.md                               # Step-by-step local setup guide (Mac/Linux/Windows)
├── requirements.txt                       # Pinned Python dependencies (dbt-bigquery + BQ SDK)
├── assets/                                # High-res infographics & architecture diagrams
│   ├── hero_bigquery_semantic_layer.jpg
│   ├── semantic_graph_topology.jpg
│   ├── fanout_chasm_trap_vs_agg.jpg
│   ├── join_pruning_benchmark.jpg
│   ├── execution_graph_ab_proof.png
│   └── production_architecture.jpg
├── dbt/                                   # Minimal working dbt-bigquery project
│   ├── dbt_project.yml
│   ├── profiles.yml                       # Uses ADC (oauth) + GCP_PROJECT_ID env var
│   ├── macros/
│   │   └── semantic_graph.sql             # 15-line custom CREATE OR REPLACE PROPERTY GRAPH materialization
│   └── models/
│       ├── sources.yml                    # bigquery-public-data.thelook_ecommerce
│       ├── entities/                      # 6 entity tables + PK/FK NOT ENFORCED contracts + 27 tests
│       └── semantic/
│           └── ecommerce_semantic_graph.sql
├── sql/                                   # Standalone copy-pasteable BigQuery Console SQL
│   ├── 01_create_node_tables.sql          # Optional non-dbt setup with PK/FK NOT ENFORCED
│   ├── 02_create_semantic_graph.sql       # Standalone CREATE OR REPLACE PROPERTY GRAPH DDL
│   ├── 03_fanout_and_chasm_trap_proof.sql # Broken naive LEFT JOIN vs accurate GRAPH_EXPAND + AGG()
│   └── 04_join_pruning_proof.sql          # 1/6, 2/6, 4/6 table-read & start_node reachability proofs
└── scripts/
    ├── semantic_api_demo.py               # Thin allowlisted Semantic Query Builder (@params + Short Query Mode)
    └── verify_and_measure.py              # Ground-truth parity assertions, A/B pruning test & Job ID printer
```

---

## Quick Start

See [`SETUP.md`](SETUP.md) for complete instructions. If you already have `gcloud` ADC and Python 3.12 configured:

```bash
export GCP_PROJECT_ID="<YOUR_GCP_PROJECT>"
export BQ_DATASET="ecommerce_semantic_demo"
export DBT_PROFILES_DIR="$(pwd)/dbt"

python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1. Create dataset (US) and build all 6 tables, 27 tests, and the Semantic Property Graph
bq mk --dataset --location=US "${GCP_PROJECT_ID}:${BQ_DATASET}"
dbt build --project-dir ./dbt

# 2. Run the Semantic Query Builder demo
python scripts/semantic_api_demo.py

# 3. Verify 100% parity against ground-truth SQL & capture live Execution Graph Job IDs
python scripts/verify_and_measure.py
```

---

## Security & Hygiene

- All project IDs in this repository are sanitized to `<YOUR_GCP_PROJECT>`.
- Authentication uses Google Cloud **Application Default Credentials (ADC)**—never commit service account keys or `.env` files (`.gitignore` excludes `*.json`, `.env`, `.venv/`, and `dbt/target/`).
