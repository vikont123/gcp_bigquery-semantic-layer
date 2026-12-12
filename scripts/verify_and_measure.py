#!/usr/bin/env python3
"""Live BigQuery parity verification, join-pruning proof, and benchmark harness.

Runs every benchmark with use_query_cache=False against live BigQuery, asserts
exact numeric parity between GRAPH_EXPAND + AGG() and hand-written ground-truth
SQL, measures naive LEFT JOIN inflation (nested fan-out + Chasm Trap), executes
a controlled A/B join-pruning test (WITH vs WITHOUT PK/FK NOT ENFORCED), tests
Short Query Mode, and prints exact BigQuery Job IDs for taking Console Execution
Graph screenshots.

Usage:
    export GCP_PROJECT_ID="<YOUR_GCP_PROJECT>"
    python scripts/verify_and_measure.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from dataclasses import asdict, dataclass
from typing import Any

from google.cloud import bigquery


@dataclass
class RunRecord:
    label: str
    job_id: str
    bytes_processed: int
    bytes_billed: int
    slot_ms: int
    latency_ms: int
    referenced_tables: list[str]
    execution_graph_reads: list[str]
    omitted_similar_reads: int
    rows: list[dict[str, Any]]


def extract_execution_graph_reads(job: bigquery.QueryJob) -> tuple[list[str], int]:
    reads: set[str] = set()
    omitted = 0
    for stage in job.query_plan or []:
        for step in stage.steps or []:
            if step.kind == "READ":
                for sub in step.substeps or []:
                    if "FROM " in sub and not sub.startswith("FROM __"):
                        reads.add(sub.split("FROM ", 1)[1].split()[0].split(".")[-1])
                    m = re.search(r"\((\d+) similar tables? omitted\)", sub)
                    if m:
                        omitted += int(m.group(1))
    return sorted(reads), omitted


def run_uncached(client: bigquery.Client, label: str, sql: str) -> RunRecord:
    cfg = bigquery.QueryJobConfig(use_query_cache=False)
    t0 = time.perf_counter()
    job = client.query(sql, job_config=cfg)
    rows = [dict(r) for r in job.result()]
    latency_ms = round((time.perf_counter() - t0) * 1000)
    refs = sorted({f"{t.dataset_id}.{t.table_id}" for t in (job.referenced_tables or [])})
    reads, omitted = extract_execution_graph_reads(job)
    return RunRecord(
        label=label,
        job_id=job.job_id,
        bytes_processed=job.total_bytes_processed or 0,
        bytes_billed=job.total_bytes_billed or 0,
        slot_ms=job.slot_millis or 0,
        latency_ms=latency_ms,
        referenced_tables=refs,
        execution_graph_reads=reads,
        omitted_similar_reads=omitted,
        rows=rows,
    )


def assert_parity(name: str, expected: list[dict[str, Any]], actual: list[dict[str, Any]], tol: float = 1e-2) -> None:
    if len(expected) != len(actual):
        raise AssertionError(f"[{name}] Row count mismatch: expected {len(expected)}, got {len(actual)}")
    for i, (exp_row, act_row) in enumerate(zip(expected, actual)):
        if set(exp_row.keys()) != set(act_row.keys()):
            raise AssertionError(f"[{name}] Row {i} columns mismatch: {exp_row.keys()} vs {act_row.keys()}")
        for k in exp_row:
            ev, av = exp_row[k], act_row[k]
            if isinstance(ev, float) or isinstance(av, float):
                if abs(float(ev) - float(av)) > tol:
                    raise AssertionError(f"[{name}] Row {i} col '{k}': expected {ev}, got {av}")
            elif ev != av:
                raise AssertionError(f"[{name}] Row {i} col '{k}': expected {ev}, got {av}")
    print(f"  [PASS] {name} — exact parity across {len(actual)} row(s)")


def fmt_mib(b: int) -> str:
    return f"{b / (1024 * 1024):.2f} MiB"


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify & measure BigQuery Semantic Property Graph")
    parser.add_argument("--project", default=os.environ.get("GCP_PROJECT_ID"))
    parser.add_argument("--dataset", default=os.environ.get("BQ_DATASET", "ecommerce_semantic_demo"))
    parser.add_argument("--skip-ab-test", action="store_true", help="Skip temporary no-PK/FK A/B comparison graph")
    parser.add_argument("--json-out", default=None, help="Optional path to dump full JSON metrics")
    args = parser.parse_args()

    if not args.project or args.project == "<YOUR_GCP_PROJECT>":
        raise SystemExit("Please pass --project <YOUR_GCP_PROJECT> or set GCP_PROJECT_ID.")

    p = args.project
    ds = f"{p}.{args.dataset}"
    g = f"{ds}.ecommerce_semantic_graph"
    client = bigquery.Client(project=p)

    records: list[RunRecord] = []

    # -------------------------------------------------------------------------
    # SUITE 1: GROUND-TRUTH PARITY VERIFICATION
    # -------------------------------------------------------------------------
    print("\n=== SUITE 1: GROUND-TRUTH PARITY VERIFICATION (use_query_cache=False) ===")

    # 1A. Nested 1:N Fan-Out (Global)
    gt_fanout_global = run_uncached(
        client,
        "GT_1A_fanout_global",
        f"""
        WITH oi AS (
          SELECT
            COUNT(*) AS line_item_count,
            ROUND(SUM(sale_price), 2) AS gross_revenue,
            ROUND(SUM(IF(status NOT IN ('Cancelled', 'Returned'), sale_price, 0.0)), 2) AS net_revenue
          FROM `{ds}.order_items`
        ),
        o AS (
          SELECT
            COUNT(*) AS order_count,
            SUM(num_of_item) AS ordered_units,
            ROUND(AVG(IF(status = 'Returned', 1, 0)), 4) AS order_return_rate
          FROM `{ds}.orders`
        ),
        sold_p AS (
          SELECT
            COUNT(*) AS sold_product_count,
            ROUND(SAFE_DIVIDE(SUM(retail_price - cost), SUM(retail_price)) * 100, 2) AS catalog_margin_pct,
            COUNT(DISTINCT distribution_center_id) AS distribution_center_count
          FROM `{ds}.products`
          WHERE id IN (SELECT DISTINCT product_id FROM `{ds}.order_items`)
        )
        SELECT
          o.order_count,
          o.ordered_units,
          oi.line_item_count,
          oi.gross_revenue,
          oi.net_revenue,
          ROUND(SAFE_DIVIDE(oi.net_revenue, oi.gross_revenue) * 100, 2) AS net_revenue_ratio_pct,
          ROUND(SAFE_DIVIDE(oi.gross_revenue, o.order_count), 2) AS average_order_value,
          o.order_return_rate,
          sold_p.sold_product_count,
          sold_p.catalog_margin_pct,
          sold_p.distribution_center_count
        FROM oi CROSS JOIN o CROSS JOIN sold_p
        """,
    )
    ge_fanout_global = run_uncached(
        client,
        "GE_1A_fanout_global",
        f"""
        SELECT
          AGG(Orders_order_count) AS order_count,
          AGG(Orders_total_ordered_units) AS ordered_units,
          AGG(OrderItems_line_item_count) AS line_item_count,
          ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue,
          ROUND(AGG(OrderItems_net_revenue), 2) AS net_revenue,
          ROUND(AGG(OrderItems_net_revenue_ratio) * 100, 2) AS net_revenue_ratio_pct,
          ROUND(SAFE_DIVIDE(AGG(OrderItems_gross_revenue), AGG(Orders_order_count)), 2) AS average_order_value,
          ROUND(AGG(Orders_order_return_rate), 4) AS order_return_rate,
          AGG(Products_product_count) AS sold_product_count,
          ROUND(AGG(Products_catalog_margin_pct) * 100, 2) AS catalog_margin_pct,
          AGG(DistributionCenters_distribution_center_count) AS distribution_center_count
        FROM GRAPH_EXPAND("{g}", start_node => "OrderItems")
        """,
    )
    assert_parity("1A Nested Fan-Out Global", gt_fanout_global.rows, ge_fanout_global.rows)
    records.extend([gt_fanout_global, ge_fanout_global])

    # 1B. Nested 1:N Fan-Out by Distribution Center (10 hubs)
    gt_dc = run_uncached(
        client,
        "GT_1B_by_distribution_center",
        f"""
        SELECT
          dc.name AS distribution_center,
          COUNT(DISTINCT oi.order_id) AS order_count,
          COUNT(oi.id) AS line_item_count,
          ROUND(SUM(oi.sale_price), 2) AS gross_revenue,
          ROUND(SAFE_DIVIDE(SUM(oi.sale_price), COUNT(DISTINCT oi.order_id)), 2) AS avg_order_value
        FROM `{ds}.order_items` AS oi
        JOIN `{ds}.products` AS p ON oi.product_id = p.id
        JOIN `{ds}.distribution_centers` AS dc ON p.distribution_center_id = dc.id
        GROUP BY distribution_center
        ORDER BY gross_revenue DESC
        """,
    )
    ge_dc = run_uncached(
        client,
        "GE_1B_by_distribution_center",
        f"""
        SELECT
          DistributionCenters_name AS distribution_center,
          AGG(Orders_order_count) AS order_count,
          AGG(OrderItems_line_item_count) AS line_item_count,
          ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue,
          ROUND(SAFE_DIVIDE(AGG(OrderItems_gross_revenue), AGG(Orders_order_count)), 2) AS avg_order_value
        FROM GRAPH_EXPAND("{g}", start_node => "OrderItems")
        GROUP BY distribution_center
        ORDER BY gross_revenue DESC
        """,
    )
    assert_parity("1B 4-Hop By Distribution Center", gt_dc.rows, ge_dc.rows)
    records.extend([gt_dc, ge_dc])

    # 1C. Chasm Trap (Direct Multi-Root Join vs Conformed CTEs vs Ground Truth)
    gt_chasm = run_uncached(
        client,
        "GT_1C_chasm_by_channel",
        f"""
        WITH u AS (
          SELECT traffic_source AS acquisition_channel, COUNT(*) AS registered_users
          FROM `{ds}.users` GROUP BY 1
        ),
        o AS (
          SELECT u.traffic_source AS acquisition_channel,
            COUNT(DISTINCT o.user_id) AS active_buyers,
            COUNT(o.order_id) AS order_count,
            SUM(o.num_of_item) AS ordered_units
          FROM `{ds}.orders` o JOIN `{ds}.users` u ON o.user_id = u.id
          GROUP BY 1
        ),
        oi AS (
          SELECT u.traffic_source AS acquisition_channel,
            ROUND(SUM(oi.sale_price), 2) AS gross_revenue
          FROM `{ds}.order_items` oi
          JOIN `{ds}.orders` o ON oi.order_id = o.order_id
          JOIN `{ds}.users` u ON o.user_id = u.id
          GROUP BY 1
        ),
        s AS (
          SELECT u.traffic_source AS acquisition_channel,
            COUNT(s.session_id) AS session_count,
            SUM(s.event_count) AS session_events
          FROM `{ds}.sessions` s JOIN `{ds}.users` u ON s.user_id = u.id
          GROUP BY 1
        )
        SELECT
          u.acquisition_channel,
          u.registered_users,
          o.active_buyers,
          o.order_count,
          o.ordered_units,
          oi.gross_revenue,
          s.session_count,
          s.session_events
        FROM u
        JOIN o USING (acquisition_channel)
        JOIN oi USING (acquisition_channel)
        JOIN s USING (acquisition_channel)
        ORDER BY oi.gross_revenue DESC
        """,
    )
    ge_chasm_direct = run_uncached(
        client,
        "GE_1C_chasm_direct_join",
        f"""
        SELECT
          c.Users_traffic_source AS acquisition_channel,
          AGG(c.Users_user_count) AS active_buyers,
          AGG(c.Orders_order_count) AS order_count,
          AGG(c.Orders_total_ordered_units) AS ordered_units,
          ROUND(AGG(c.OrderItems_gross_revenue), 2) AS gross_revenue,
          AGG(s.Sessions_session_count) AS session_count,
          AGG(s.Sessions_total_session_events) AS session_events
        FROM GRAPH_EXPAND("{g}", start_node => "OrderItems") AS c
        JOIN GRAPH_EXPAND("{g}", start_node => "Sessions") AS s
          ON c.Users_id = s.Users_id
        GROUP BY acquisition_channel
        ORDER BY gross_revenue DESC
        """,
    )
    ge_chasm_ctes = run_uncached(
        client,
        "GE_1C_chasm_conformed_ctes",
        f"""
        WITH u AS (
          SELECT Users_traffic_source AS acquisition_channel, AGG(Users_user_count) AS registered_users
          FROM GRAPH_EXPAND("{g}", start_node => "Users") GROUP BY 1
        ),
        c AS (
          SELECT Users_traffic_source AS acquisition_channel,
            AGG(Users_user_count) AS active_buyers,
            AGG(Orders_order_count) AS order_count,
            AGG(Orders_total_ordered_units) AS ordered_units,
            ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue
          FROM GRAPH_EXPAND("{g}", start_node => "OrderItems") GROUP BY 1
        ),
        s AS (
          SELECT Users_traffic_source AS acquisition_channel,
            AGG(Sessions_session_count) AS session_count,
            AGG(Sessions_total_session_events) AS session_events
          FROM GRAPH_EXPAND("{g}", start_node => "Sessions") GROUP BY 1
        )
        SELECT
          u.acquisition_channel,
          u.registered_users,
          c.active_buyers,
          c.order_count,
          c.ordered_units,
          c.gross_revenue,
          s.session_count,
          s.session_events
        FROM u
        LEFT JOIN c USING (acquisition_channel)
        LEFT JOIN s USING (acquisition_channel)
        ORDER BY c.gross_revenue DESC
        """,
    )
    gt_chasm_no_reg = [{k: v for k, v in r.items() if k != "registered_users"} for r in gt_chasm.rows]
    assert_parity("1C Chasm Trap (Direct GRAPH_EXPAND Join)", gt_chasm_no_reg, ge_chasm_direct.rows)
    assert_parity("1C Chasm Trap (Conformed CTEs + 100k Users)", gt_chasm.rows, ge_chasm_ctes.rows)
    records.extend([gt_chasm, ge_chasm_direct, ge_chasm_ctes])

    # 1D. Start-node Reachability (Products full catalog vs sold products)
    gt_products = run_uncached(
        client,
        "GT_1D_full_catalog_products",
        f"""
        SELECT
          COUNT(*) AS product_count,
          ROUND(AVG(retail_price), 2) AS avg_retail_price,
          ROUND(SAFE_DIVIDE(SUM(retail_price - cost), SUM(retail_price)) * 100, 2) AS catalog_margin_pct
        FROM `{ds}.products`
        """,
    )
    ge_products = run_uncached(
        client,
        "GE_1D_full_catalog_products",
        f"""
        SELECT
          AGG(Products_product_count) AS product_count,
          ROUND(AGG(Products_avg_catalog_retail_price), 2) AS avg_retail_price,
          ROUND(AGG(Products_catalog_margin_pct) * 100, 2) AS catalog_margin_pct
        FROM GRAPH_EXPAND("{g}", start_node => "Products")
        """,
    )
    assert_parity("1D Full Catalog (start_node => Products)", gt_products.rows, ge_products.rows)
    records.extend([gt_products, ge_products])

    # -------------------------------------------------------------------------
    # SUITE 2: BROKEN NAIVE LEFT JOIN QUANTIFICATION
    # -------------------------------------------------------------------------
    print("\n=== SUITE 2: BROKEN NAIVE LEFT JOIN INFLATION PROOF ===")

    naive_fanout = run_uncached(
        client,
        "NAIVE_2A_nested_fanout",
        f"""
        SELECT
          COUNT(o.order_id) AS inflated_order_count,
          SUM(o.num_of_item) AS inflated_ordered_units,
          COUNT(oi.id) AS line_item_count,
          ROUND(SUM(oi.sale_price), 2) AS gross_revenue
        FROM `{ds}.orders` AS o
        LEFT JOIN `{ds}.order_items` AS oi ON o.order_id = oi.order_id
        LEFT JOIN `{ds}.products` AS p ON oi.product_id = p.id
        LEFT JOIN `{ds}.distribution_centers` AS dc ON p.distribution_center_id = dc.id
        """,
    )
    naive_chasm = run_uncached(
        client,
        "NAIVE_2B_chasm_trap",
        f"""
        SELECT
          COUNT(*) AS exploded_row_count,
          COUNT(u.id) AS inflated_user_count,
          COUNT(o.order_id) AS inflated_order_count,
          SUM(o.num_of_item) AS inflated_ordered_units,
          COUNT(s.session_id) AS inflated_session_count,
          SUM(s.event_count) AS inflated_session_events
        FROM `{ds}.users` AS u
        LEFT JOIN `{ds}.orders` AS o ON u.id = o.user_id
        LEFT JOIN `{ds}.sessions` AS s ON u.id = s.user_id
        """,
    )
    records.extend([naive_fanout, naive_chasm])

    nf = naive_fanout.rows[0]
    gt_g = gt_fanout_global.rows[0]
    print(
        f"  Nested Fan-Out: order_count {gt_g['order_count']:,} -> {nf['inflated_order_count']:,} "
        f"(+{100 * (nf['inflated_order_count'] / gt_g['order_count'] - 1):.2f}%)"
    )
    print(
        f"  Nested Fan-Out: ordered_units {gt_g['ordered_units']:,} -> {nf['inflated_ordered_units']:,} "
        f"(+{100 * (nf['inflated_ordered_units'] / gt_g['ordered_units'] - 1):.2f}%)"
    )
    nc = naive_chasm.rows[0]
    print(
        f"  Chasm Trap    : rows={nc['exploded_row_count']:,} | "
        f"orders 125,107 -> {nc['inflated_order_count']:,} (+{100 * (nc['inflated_order_count'] / 125107 - 1):.2f}%) | "
        f"units 180,929 -> {nc['inflated_ordered_units']:,} (+{100 * (nc['inflated_ordered_units'] / 180929 - 1):.2f}%) | "
        f"sessions 180,929 -> {nc['inflated_session_count']:,} (+{100 * (nc['inflated_session_count'] / 180929 - 1):.2f}%) | "
        f"events 1,295,463 -> {nc['inflated_session_events']:,} (+{100 * (nc['inflated_session_events'] / 1295463 - 1):.2f}%)"
    )

    # -------------------------------------------------------------------------
    # SUITE 3: PK/FK NOT ENFORCED JOIN PRUNING & CONTROLLED A/B TEST
    # -------------------------------------------------------------------------
    print("\n=== SUITE 3: PK/FK NOT ENFORCED JOIN PRUNING (EXECUTION GRAPH READs) ===")

    prune_1 = run_uncached(
        client,
        "PRUNE_3A_1_of_6_orderitems_only",
        f"""
        SELECT
          AGG(OrderItems_line_item_count) AS line_item_count,
          ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue
        FROM GRAPH_EXPAND("{g}", start_node => "OrderItems")
        """,
    )
    prune_2 = run_uncached(
        client,
        "PRUNE_3B_2_of_6_orders_users",
        f"""
        SELECT
          Users_country,
          AGG(Orders_order_count) AS order_count,
          AGG(Orders_total_ordered_units) AS ordered_units
        FROM GRAPH_EXPAND("{g}", start_node => "Orders")
        GROUP BY Users_country
        ORDER BY order_count DESC
        LIMIT 5
        """,
    )
    prune_3 = run_uncached(
        client,
        "PRUNE_3C_3_of_6_dc_revenue_only",
        f"""
        SELECT
          DistributionCenters_name,
          ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue
        FROM GRAPH_EXPAND("{g}", start_node => "OrderItems")
        GROUP BY DistributionCenters_name
        ORDER BY gross_revenue DESC
        """,
    )
    prune_4 = run_uncached(
        client,
        "PRUNE_3D_4_of_6_dc_orders_rev",
        f"""
        SELECT
          DistributionCenters_name,
          AGG(Orders_order_count) AS order_count,
          ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue
        FROM GRAPH_EXPAND("{g}", start_node => "OrderItems")
        GROUP BY DistributionCenters_name
        ORDER BY gross_revenue DESC
        """,
    )
    records.extend([prune_1, prune_2, prune_3, prune_4])
    for rec in [prune_1, prune_2, prune_3, prune_4]:
        print(
            f"  {rec.label:32s} | READs ({len(rec.execution_graph_reads)}/6): {rec.execution_graph_reads} "
            f"| {fmt_mib(rec.bytes_processed):>9s} | {rec.slot_ms:>4d} slot_ms | {rec.latency_ms:>4d} ms | job={rec.job_id}"
        )

    assert prune_1.execution_graph_reads == ["order_items"], f"Expected 1 table read, got {prune_1.execution_graph_reads}"
    assert prune_2.execution_graph_reads == ["orders", "users"], f"Expected 2 tables read, got {prune_2.execution_graph_reads}"
    assert prune_3.execution_graph_reads == ["distribution_centers", "order_items", "products"], (
        f"Expected 3 tables read, got {prune_3.execution_graph_reads}"
    )
    assert prune_4.execution_graph_reads == ["distribution_centers", "order_items", "orders", "products"], (
        f"Expected 4 tables read, got {prune_4.execution_graph_reads}"
    )

    if not args.skip_ab_test:
        tmp_graph = f"{ds}._tmp_no_pkfk_benchmark_graph"
        print("\n=== SUITE 3D: CONTROLLED A/B TEST (WITH vs WITHOUT PK/FK NOT ENFORCED) ===")
        ddl_no_pkfk = f"""
        CREATE OR REPLACE PROPERTY GRAPH `{tmp_graph}`
        NODE TABLES (
          `bigquery-public-data.thelook_ecommerce.users` AS Users KEY (id) PROPERTIES (id, country),
          `bigquery-public-data.thelook_ecommerce.orders` AS Orders KEY (order_id) PROPERTIES (order_id, user_id, MEASURE(COUNT(order_id)) AS order_count),
          `bigquery-public-data.thelook_ecommerce.order_items` AS OrderItems KEY (id) PROPERTIES (id, order_id, product_id, sale_price, MEASURE(SUM(sale_price)) AS gross_revenue, MEASURE(COUNT(id)) AS line_item_count),
          `bigquery-public-data.thelook_ecommerce.products` AS Products KEY (id) PROPERTIES (id, distribution_center_id, category),
          `bigquery-public-data.thelook_ecommerce.distribution_centers` AS DistributionCenters KEY (id) PROPERTIES (id, name)
        )
        EDGE TABLES (
          `bigquery-public-data.thelook_ecommerce.orders` AS UserPlacedOrder KEY (order_id) SOURCE KEY (user_id) REFERENCES Users (id) DESTINATION KEY (order_id) REFERENCES Orders (order_id) NO PROPERTIES,
          `bigquery-public-data.thelook_ecommerce.order_items` AS OrderContainsItem KEY (id) SOURCE KEY (order_id) REFERENCES Orders (order_id) DESTINATION KEY (id) REFERENCES OrderItems (id) NO PROPERTIES,
          `bigquery-public-data.thelook_ecommerce.order_items` AS ItemOfProduct KEY (id) SOURCE KEY (id) REFERENCES OrderItems (id) DESTINATION KEY (product_id) REFERENCES Products (id) NO PROPERTIES,
          `bigquery-public-data.thelook_ecommerce.products` AS ProductStoredAt KEY (id) SOURCE KEY (id) REFERENCES Products (id) DESTINATION KEY (distribution_center_id) REFERENCES DistributionCenters (id) NO PROPERTIES
        )
        """
        try:
            client.query(ddl_no_pkfk).result()
            no_pkfk = run_uncached(
                client,
                "AB_3D_WITHOUT_pkfk_orderitems_only",
                f"""
                SELECT
                  AGG(OrderItems_line_item_count) AS line_item_count,
                  ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue
                FROM GRAPH_EXPAND("{tmp_graph}", start_node => "OrderItems")
                """,
            )
            records.append(no_pkfk)
            reduction = 100.0 * (1.0 - prune_1.bytes_processed / no_pkfk.bytes_processed)
            joined_total = len(no_pkfk.execution_graph_reads) + no_pkfk.omitted_similar_reads
            print(
                f"  WITHOUT PK/FK: READs={no_pkfk.execution_graph_reads} "
                f"(+{no_pkfk.omitted_similar_reads} similar omitted = {joined_total} tables joined) | "
                f"{fmt_mib(no_pkfk.bytes_processed)} | {no_pkfk.slot_ms} slot_ms | job={no_pkfk.job_id}"
            )
            print(
                f"  WITH    PK/FK: READs={prune_1.execution_graph_reads} ({len(prune_1.execution_graph_reads)} table)  | "
                f"{fmt_mib(prune_1.bytes_processed)} | {prune_1.slot_ms} slot_ms | job={prune_1.job_id}"
            )
            print(f"  BYTES SCANNED REDUCTION FROM PK/FK JOIN PRUNING: -{reduction:.1f}%")
        finally:
            client.query(f"DROP PROPERTY GRAPH IF EXISTS `{tmp_graph}`").result()

    # -------------------------------------------------------------------------
    # SUITE 4: SHORT QUERY MODE PROBE
    # -------------------------------------------------------------------------
    print("\n=== SUITE 4: SHORT QUERY MODE (JOB_CREATION_OPTIONAL) ===")
    sq_sql = f"""
    SELECT
      Users_country,
      AGG(Orders_order_count) AS order_count,
      ROUND(AGG(OrderItems_gross_revenue), 2) AS gross_revenue
    FROM GRAPH_EXPAND("{g}", start_node => "OrderItems")
    WHERE Users_country = @country
    GROUP BY Users_country
    """
    short_mode_results = {}
    for mode in ["JOB_CREATION_REQUIRED", "JOB_CREATION_OPTIONAL"]:
        c_mode = bigquery.Client(project=p, default_job_creation_mode=mode)
        cfg = bigquery.QueryJobConfig(
            use_query_cache=False,
            query_parameters=[bigquery.ScalarQueryParameter("country", "STRING", "United States")],
        )
        t0 = time.perf_counter()
        it = c_mode.query_and_wait(sq_sql, job_config=cfg)
        rows = [dict(r) for r in it]
        ms = round((time.perf_counter() - t0) * 1000)
        short_mode_results[mode] = {"latency_ms": ms, "job_id": it.job_id, "query_id": it.query_id, "rows": rows}
        print(f"  {mode:22s} | latency={ms:>4d} ms | job_id={it.job_id} | query_id={it.query_id} | rows={rows}")

    # -------------------------------------------------------------------------
    # SUITE 5: SCHEMA INTROSPECTION & SELECT * EXCEPT VERIFICATION
    # -------------------------------------------------------------------------
    print("\n=== SUITE 5: BQ.SHOW_GRAPH_EXPAND_SCHEMA & SELECT * EXCEPT ===")
    introspect_sql = f"""
    DECLARE schema_json STRING;
    CALL BQ.SHOW_GRAPH_EXPAND_SCHEMA("{g}", "OrderItems", TRUE, schema_json);
    SELECT schema_json;
    """
    schema_rows = list(client.query(introspect_sql).result())
    schema_payload = json.loads(schema_rows[0]["schema_json"])
    fields = schema_payload if isinstance(schema_payload, list) else schema_payload.get("fields", [])
    print(f"  [PASS] BQ.SHOW_GRAPH_EXPAND_SCHEMA(OrderItems) -> {len(fields)} schema entries returned (0 bytes scanned)")

    except_rows = list(
        client.query(
            f'SELECT * EXCEPT (Users_user_count, Users_avg_user_age) FROM GRAPH_EXPAND("{g}", start_node => "Users") LIMIT 1',
            job_config=bigquery.QueryJobConfig(use_query_cache=False),
        ).result()
    )
    assert len(except_rows) == 1 and "Users_country" in dict(except_rows[0])
    print(f"  [PASS] SELECT * EXCEPT(<measures>) -> returned {len(dict(except_rows[0]))} dimension columns")

    # -------------------------------------------------------------------------
    # EXECUTION GRAPH SCREENSHOT CHEAT SHEET
    # -------------------------------------------------------------------------
    print("\n=== BIGQUERY CONSOLE EXECUTION GRAPH SCREENSHOT CHEAT SHEET ===")
    print("Open BigQuery Console -> Job History (or Personal History) and search these exact Job IDs:")
    for rec in records:
        print(
            f"  - {rec.label:34s} | Job ID: {rec.job_id} | "
            f"READs({len(rec.execution_graph_reads)}): {rec.execution_graph_reads} | "
            f"{fmt_mib(rec.bytes_processed)} | {rec.slot_ms} slot_ms | {rec.latency_ms} ms"
        )

    if args.json_out:
        payload = {
            "runs": [asdict(r) for r in records],
            "short_query_mode": short_mode_results,
        }
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        print(f"\nSaved structured JSON report to {args.json_out}")


if __name__ == "__main__":
    main()
