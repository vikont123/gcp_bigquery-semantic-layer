# Local Environment Setup Guide (`SETUP.md`)

Follow this step-by-step guide to reproduce the entire **BigQuery Native Semantic Layer** environment on your own computer—using your own GCP project and the public `bigquery-public-data.thelook_ecommerce` dataset.

> **Cost note:** Every table and query in this demo scans single-digit to low-hundred MB (under 300 MB total for a full build + verification suite), which fits well inside BigQuery's **1 TB/month free query tier**.

---

## Prerequisites

1. **A Google Cloud Project** (`<YOUR_GCP_PROJECT>`) with the **BigQuery API** enabled, running on **On-Demand**, **Enterprise**, or **Enterprise Plus** pricing (*BigQuery Graph Measures / `GRAPH_EXPAND` are not supported on Standard Edition*).
2. **IAM Permissions** on `<YOUR_GCP_PROJECT>`:
   - `roles/bigquery.dataEditor` (includes `bigquery.propertyGraphs.*` permissions needed to create/replace property graphs, plus table creation in `ecommerce_semantic_demo`)
   - `roles/bigquery.jobUser` (to run queries and dbt jobs)
3. **Google Cloud CLI (`gcloud`)** installed: [Install gcloud CLI](https://cloud.google.com/sdk/docs/install).
4. **Python 3.10 – 3.12** installed (Python 3.12 recommended).
5. **Git** installed.

---

## Step 1: Clone the Repository

```bash
git clone https://github.com/vikont123/gcp_bigquery-semantic-layer.git
cd gcp_bigquery-semantic-layer
```

---

## Step 2: Authenticate with Google Cloud (ADC — No Service Account Keys)

Never store service account JSON keys inside your repository. This project uses **Application Default Credentials (ADC)** via `gcloud`:

```bash
# 1. Authenticate your CLI and set your active project
gcloud auth login
gcloud config set project <YOUR_GCP_PROJECT>

# 2. Enable the BigQuery API (safe if already enabled)
gcloud services enable bigquery.googleapis.com

# 3. Create local Application Default Credentials for Python & dbt-bigquery
gcloud auth application-default login
gcloud auth application-default set-quota-project <YOUR_GCP_PROJECT>
```

Export the environment variables used by `dbt/profiles.yml` and the Python scripts:

```bash
export GCP_PROJECT_ID="<YOUR_GCP_PROJECT>"
export BQ_DATASET="ecommerce_semantic_demo"
export DBT_PROFILES_DIR="$(pwd)/dbt"
```

*(On Windows PowerShell, use `$env:GCP_PROJECT_ID="<YOUR_GCP_PROJECT>"`, `$env:BQ_DATASET="ecommerce_semantic_demo"`, and `$env:DBT_PROFILES_DIR="$PWD\dbt"`.)*

---

## Step 3: Create a Python Virtual Environment & Install Dependencies

Always isolate dependencies inside a local `.venv` (already listed in `.gitignore`):

```bash
# macOS / Linux (prefer python3.12 if multiple versions are installed)
python3.12 -m venv .venv
source .venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt

# Verify dbt and the BigQuery adapter
dbt --version
```

> **Windows PowerShell activation:** `.venv\Scripts\Activate.ps1`

`requirements.txt` installs `dbt-core>=1.9,<1.11`, `dbt-bigquery>=1.9,<1.10`, and `google-cloud-bigquery>=3.25` using prebuilt wheels.

---

## Step 4: Build the Tables & Semantic Property Graph

Choose **Option A (dbt-bigquery — recommended)** or **Option B (BigQuery Console SQL only)**.

### Option A: Build with `dbt-bigquery` (Recommended)

1. Verify connectivity to BigQuery:
   ```bash
   dbt debug --project-dir ./dbt
   ```
   Confirm `Connection test: [OK connection ok]`.

2. Create the dataset in location `US` (if it does not exist yet):
   ```bash
   bq mk --dataset --location=US "${GCP_PROJECT_ID}:${BQ_DATASET}"
   ```
   *(Or run `CREATE SCHEMA IF NOT EXISTS ... OPTIONS (location = 'US')` in BigQuery Console.)*

3. Run the full dbt build (6 entity tables with `PK/FK NOT ENFORCED` contracts, 26 data tests, 1 unit test, and the custom `semantic_graph` materialization):
   ```bash
   dbt build --project-dir ./dbt
   ```
   Expected result:
   ```text
   Finished running 1 semantic graph model, 6 table models, 26 data tests, 1 unit test
   Completed successfully
   Done. PASS=34 WARN=0 ERROR=0 SKIP=0 NO-OP=0 TOTAL=34
   ```

4. Verify the 11 `NOT ENFORCED` constraints (6 PKs + 5 FKs) and the Property Graph landed in BigQuery:
   ```bash
   bq query --use_legacy_sql=false "
   SELECT table_name, constraint_type, constraint_name, enforced
   FROM \`${GCP_PROJECT_ID}.${BQ_DATASET}\`.INFORMATION_SCHEMA.TABLE_CONSTRAINTS
   ORDER BY table_name, constraint_type"

   bq query --use_legacy_sql=false "
   SELECT property_graph_name
   FROM \`${GCP_PROJECT_ID}.${BQ_DATASET}\`.INFORMATION_SCHEMA.PROPERTY_GRAPHS"
   ```

### Option B: Build via BigQuery Console SQL Only (No dbt)

1. Open [BigQuery Studio](https://console.cloud.google.com/bigquery).
2. Open [`sql/01_create_node_tables.sql`](sql/01_create_node_tables.sql), replace `<YOUR_GCP_PROJECT>` with your GCP project ID, and click **Run**.
3. Open [`sql/02_create_semantic_graph.sql`](sql/02_create_semantic_graph.sql), replace `<YOUR_GCP_PROJECT>`, and click **Run**.

---

## Step 5: Run the Verification & Benchmark Suite

### 1. Run the Python Semantic Query Builder Demo

Executes three live queries (Short Query Mode + parameterized country filter, 4-hop nested 1:N fan-out by distribution center, and automatic Chasm Trap split across `Users`, `OrderItems`, and `Sessions`):

```bash
python scripts/semantic_api_demo.py
```

### 2. Run the Full Ground-Truth Parity & Join-Pruning Harness

Runs every query with `use_query_cache=False`, asserts exact parity against hand-written ground-truth SQL, quantifies naive `LEFT JOIN` inflation, executes a controlled A/B test (`WITH` vs `WITHOUT` `PK/FK NOT ENFORCED`), probes Short Query Mode, and prints the exact BigQuery Job IDs for Console Execution Graph inspection:

```bash
python scripts/verify_and_measure.py
```

*(Pass `--skip-ab-test` if you want to skip the temporary unconstrained comparison graph, or `--json-out /tmp/results.json` to save raw metrics.)*

### 3. Explore Interactive Proof Scripts in BigQuery Console

1. In BigQuery Studio, click **More → Query settings → Advanced options → uncheck "Use cached results"**.
2. Copy-paste queries from [`sql/03_fanout_and_chasm_trap_proof.sql`](sql/03_fanout_and_chasm_trap_proof.sql) and [`sql/04_join_pruning_proof.sql`](sql/04_join_pruning_proof.sql) (replacing `<YOUR_GCP_PROJECT>`).
3. After running any query in `04_join_pruning_proof.sql`, open the **Execution Graph** tab in the Job Results panel to verify how many tables BigQuery actually scanned (`1/6`, `2/6`, or `4/6`).

---

## Step 6: Cleanup (Optional)

When you are finished experimenting, delete the demo dataset (and all 6 tables + the property graph inside it):

```bash
bq rm -r -f -d "${GCP_PROJECT_ID}:${BQ_DATASET}"
```

---

## Troubleshooting

| Issue | Cause & Fix |
| :--- | :--- |
| `Please pass --project <YOUR_GCP_PROJECT> or set GCP_PROJECT_ID` | Export `GCP_PROJECT_ID="<YOUR_GCP_PROJECT>"` or pass `--project <YOUR_GCP_PROJECT>` directly to the Python script. |
| `Dataset ... not found in location US` | `bigquery-public-data.thelook_ecommerce` lives in multi-region `US`. Ensure `ecommerce_semantic_demo` is created in `US`, not a regional location like `us-central1` or `EU`. |
| `Could not automatically determine credentials` | Run `gcloud auth application-default login` and `gcloud auth application-default set-quota-project <YOUR_GCP_PROJECT>`. |
| `Execution Graph` shows `0 B processed` / cached result | Uncheck **Use cached results** in BigQuery Console Query Settings (the Python scripts already force `use_query_cache=False`). |
| `dbt-core` install tries to compile `dbt-core-experimental-parser` | Use Python 3.12 and `pip install -r requirements.txt`, which pins `dbt-core>=1.9,<1.11` and `dbt-bigquery>=1.9,<1.10`. |
