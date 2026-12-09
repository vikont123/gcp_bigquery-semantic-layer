#!/usr/bin/env python3
"""Lightweight Python Semantic Query Builder over BigQuery's native Property Graph.

Demonstrates how a thin backend API or AI tool can compile structured semantic
requests (dimensions, measures, filters) into safe, parameterized BigQuery SQL
using GRAPH_EXPAND() and AGG():
  - Strict allowlist of governed dimensions & measures (zero SQL injection).
  - Automatic start_node selection for minimal joins & PK/FK join pruning.
  - Automatic Chasm Trap detection (splits multi-fact-root requests into
    conformed-dimension CTEs so Orders and Sessions never cross-multiply).
  - Stateless @query_parameters and optional Short Query Mode
    (default_job_creation_mode="JOB_CREATION_OPTIONAL").

Usage:
    export GCP_PROJECT_ID="<YOUR_GCP_PROJECT>"
    python scripts/semantic_api_demo.py
"""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass
from typing import Any

from google.cloud import bigquery


@dataclass(frozen=True)
class DimensionDef:
    column: str
    node: str
    param_type: str = "STRING"


@dataclass(frozen=True)
class MeasureDef:
    expression: str  # SQL aggregate expression using AGG(...)
    nodes: tuple[str, ...]  # Graph nodes required to compute this measure


# Governed semantic catalog matching ecommerce_semantic_graph
DIMENSIONS: dict[str, DimensionDef] = {
    "user_country": DimensionDef("Users_country", "Users", "STRING"),
    "user_traffic_source": DimensionDef("Users_traffic_source", "Users", "STRING"),
    "user_age_group": DimensionDef("Users_age_group", "Users", "STRING"),
    "user_gender": DimensionDef("Users_gender", "Users", "STRING"),
    "order_status": DimensionDef("Orders_status", "Orders", "STRING"),
    "product_category": DimensionDef("Products_category", "Products", "STRING"),
    "product_department": DimensionDef("Products_department", "Products", "STRING"),
    "product_brand": DimensionDef("Products_brand", "Products", "STRING"),
    "distribution_center": DimensionDef("DistributionCenters_name", "DistributionCenters", "STRING"),
    "session_browser": DimensionDef("Sessions_browser", "Sessions", "STRING"),
    "session_traffic_source": DimensionDef("Sessions_traffic_source", "Sessions", "STRING"),
}

MEASURES: dict[str, MeasureDef] = {
    "user_count": MeasureDef("AGG(Users_user_count)", ("Users",)),
    "avg_user_age": MeasureDef("ROUND(AGG(Users_avg_user_age), 1)", ("Users",)),
    "order_count": MeasureDef("AGG(Orders_order_count)", ("Orders",)),
    "ordered_units": MeasureDef("AGG(Orders_total_ordered_units)", ("Orders",)),
    "order_return_rate": MeasureDef("ROUND(AGG(Orders_order_return_rate), 4)", ("Orders",)),
    "line_item_count": MeasureDef("AGG(OrderItems_line_item_count)", ("OrderItems",)),
    "gross_revenue": MeasureDef("ROUND(AGG(OrderItems_gross_revenue), 2)", ("OrderItems",)),
    "net_revenue": MeasureDef("ROUND(AGG(OrderItems_net_revenue), 2)", ("OrderItems",)),
    "net_revenue_ratio_pct": MeasureDef("ROUND(AGG(OrderItems_net_revenue_ratio) * 100, 2)", ("OrderItems",)),
    "avg_item_price": MeasureDef("ROUND(AGG(OrderItems_avg_item_price), 2)", ("OrderItems",)),
    "average_order_value": MeasureDef(
        "ROUND(SAFE_DIVIDE(AGG(OrderItems_gross_revenue), AGG(Orders_order_count)), 2)",
        ("OrderItems", "Orders"),
    ),
    "product_count": MeasureDef("AGG(Products_product_count)", ("Products",)),
    "avg_catalog_retail_price": MeasureDef("ROUND(AGG(Products_avg_catalog_retail_price), 2)", ("Products",)),
    "catalog_margin_pct": MeasureDef("ROUND(AGG(Products_catalog_margin_pct) * 100, 2)", ("Products",)),
    "distribution_center_count": MeasureDef(
        "AGG(DistributionCenters_distribution_center_count)", ("DistributionCenters",)
    ),
    "session_count": MeasureDef("AGG(Sessions_session_count)", ("Sessions",)),
    "session_events": MeasureDef("AGG(Sessions_total_session_events)", ("Sessions",)),
    "avg_session_duration_sec": MeasureDef("ROUND(AGG(Sessions_avg_session_duration_sec), 1)", ("Sessions",)),
}

# Reachable nodes per GRAPH_EXPAND start_node (verified live against BigQuery)
START_NODE_REACHABILITY: list[tuple[str, set[str]]] = [
    ("Users", {"Users"}),
    ("DistributionCenters", {"DistributionCenters"}),
    ("Products", {"Products", "DistributionCenters"}),
    ("Orders", {"Orders", "Users"}),
    ("Sessions", {"Sessions", "Users"}),
    ("OrderItems", {"OrderItems", "Orders", "Users", "Products", "DistributionCenters"}),
]


class SemanticQueryBuilder:
    """Compiles validated semantic requests into parameterized BigQuery SQL."""

    def __init__(self, project_id: str, dataset_id: str = "ecommerce_semantic_demo", graph_name: str = "ecommerce_semantic_graph"):
        self.project_id = project_id
        self.dataset_id = dataset_id
        self.graph_fqn = f"{project_id}.{dataset_id}.{graph_name}"

    def _validate(
        self,
        measures: list[str],
        dimensions: list[str],
        filters: dict[str, Any],
    ) -> None:
        if not measures:
            raise ValueError("At least one measure is required.")
        for m in measures:
            if m not in MEASURES:
                raise ValueError(f"Unknown measure '{m}'. Allowed: {sorted(MEASURES)}")
        for d in dimensions:
            if d not in DIMENSIONS:
                raise ValueError(f"Unknown dimension '{d}'. Allowed: {sorted(DIMENSIONS)}")
        for f in filters:
            if f not in DIMENSIONS:
                raise ValueError(f"Unknown filter dimension '{f}'. Allowed: {sorted(DIMENSIONS)}")

    @staticmethod
    def _pick_single_start_node(required_nodes: set[str]) -> str | None:
        for start_node, reachable in START_NODE_REACHABILITY:
            if required_nodes.issubset(reachable):
                return start_node
        return None

    def _build_where_and_params(
        self,
        filters: dict[str, Any],
        allowed_nodes: set[str] | None = None,
    ) -> tuple[str, list[bigquery.ScalarQueryParameter | bigquery.ArrayQueryParameter]]:
        clauses: list[str] = []
        params: list[bigquery.ScalarQueryParameter | bigquery.ArrayQueryParameter] = []
        for idx, (dim_name, val) in enumerate(filters.items()):
            dim = DIMENSIONS[dim_name]
            if allowed_nodes is not None and dim.node not in allowed_nodes:
                continue
            pname = f"p_{idx}_{dim_name}"
            if isinstance(val, (list, tuple)):
                clauses.append(f"{dim.column} IN UNNEST(@{pname})")
                params.append(bigquery.ArrayQueryParameter(pname, dim.param_type, list(val)))
            else:
                clauses.append(f"{dim.column} = @{pname}")
                params.append(bigquery.ScalarQueryParameter(pname, dim.param_type, val))
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where_sql, params

    def build_sql(
        self,
        measures: list[str],
        dimensions: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        order_by: str | None = None,
        limit: int = 20,
    ) -> tuple[str, list[bigquery.ScalarQueryParameter | bigquery.ArrayQueryParameter], str]:
        dimensions = dimensions or []
        filters = filters or {}
        self._validate(measures, dimensions, filters)

        req_nodes: set[str] = set()
        for m in measures:
            req_nodes.update(MEASURES[m].nodes)
        for d in dimensions:
            req_nodes.add(DIMENSIONS[d].node)
        for f in filters:
            req_nodes.add(DIMENSIONS[f].node)

        start_node = self._pick_single_start_node(req_nodes)
        order_col = order_by or measures[0]
        if order_col not in measures and order_col not in dimensions:
            raise ValueError(f"order_by '{order_col}' must be in requested measures or dimensions.")

        if start_node is not None:
            # Single-branch query (optimal join pruning via minimal start_node)
            select_items = [f"{DIMENSIONS[d].column} AS {d}" for d in dimensions]
            select_items += [f"{MEASURES[m].expression} AS {m}" for m in measures]
            where_sql, params = self._build_where_and_params(filters)
            group_sql = f"GROUP BY {', '.join(dimensions)}" if dimensions else ""
            sql = "\n".join(
                part
                for part in [
                    "SELECT",
                    "  " + ",\n  ".join(select_items),
                    f'FROM GRAPH_EXPAND("{self.graph_fqn}", start_node => "{start_node}")',
                    where_sql,
                    group_sql,
                    f"ORDER BY {order_col} DESC",
                    f"LIMIT {int(limit)}",
                ]
                if part
            )
            return sql, params, f"single_root({start_node})"

        # Multi-fact-root Chasm Trap query (e.g., Commerce + Sessions over conformed Users dimensions)
        non_user_dims = [d for d in dimensions if DIMENSIONS[d].node != "Users"]
        if non_user_dims:
            raise ValueError(
                f"Cross-branch (Chasm Trap) queries must group by conformed Users dimensions only; "
                f"got non-Users dimensions: {non_user_dims}"
            )

        user_measures = [m for m in measures if set(MEASURES[m].nodes) == {"Users"}]
        session_measures = [m for m in measures if "Sessions" in MEASURES[m].nodes]
        commerce_measures = [
            m for m in measures if m not in user_measures and m not in session_measures
        ]

        where_sql, params = self._build_where_and_params(filters, allowed_nodes={"Users"})
        dim_select = ", ".join(f"{DIMENSIONS[d].column} AS {d}" for d in dimensions)
        group_sql = f"GROUP BY {', '.join(dimensions)}" if dimensions else ""

        ctes: list[str] = []
        cte_aliases: list[tuple[str, list[str]]] = []

        if user_measures:
            m_sql = ", ".join(f"{MEASURES[m].expression} AS {m}" for m in user_measures)
            sel = f"{dim_select}, {m_sql}" if dim_select else m_sql
            body = "\n  ".join(
                line
                for line in [
                    f"SELECT {sel}",
                    f'FROM GRAPH_EXPAND("{self.graph_fqn}", start_node => "Users")',
                    where_sql,
                    group_sql,
                ]
                if line
            )
            ctes.append(f"user_base AS (\n  {body}\n)")
            cte_aliases.append(("user_base", user_measures))

        if commerce_measures:
            c_nodes = {n for m in commerce_measures for n in MEASURES[m].nodes}
            c_start = self._pick_single_start_node(c_nodes | {"Users"}) or "OrderItems"
            m_sql = ", ".join(f"{MEASURES[m].expression} AS {m}" for m in commerce_measures)
            sel = f"{dim_select}, {m_sql}" if dim_select else m_sql
            body = "\n  ".join(
                line
                for line in [
                    f"SELECT {sel}",
                    f'FROM GRAPH_EXPAND("{self.graph_fqn}", start_node => "{c_start}")',
                    where_sql,
                    group_sql,
                ]
                if line
            )
            ctes.append(f"commerce AS (\n  {body}\n)")
            cte_aliases.append(("commerce", commerce_measures))

        if session_measures:
            m_sql = ", ".join(f"{MEASURES[m].expression} AS {m}" for m in session_measures)
            sel = f"{dim_select}, {m_sql}" if dim_select else m_sql
            body = "\n  ".join(
                line
                for line in [
                    f"SELECT {sel}",
                    f'FROM GRAPH_EXPAND("{self.graph_fqn}", start_node => "Sessions")',
                    where_sql,
                    group_sql,
                ]
                if line
            )
            ctes.append(f"engagement AS (\n  {body}\n)")
            cte_aliases.append(("engagement", session_measures))

        base_cte = cte_aliases[0][0]
        join_clauses = []
        for alias, _ in cte_aliases[1:]:
            if dimensions:
                join_clauses.append(f"LEFT JOIN {alias} USING ({', '.join(dimensions)})")
            else:
                join_clauses.append(f"CROSS JOIN {alias}")

        final_cols = list(dimensions) + list(measures)
        sql = (
            "WITH\n"
            + ",\n".join(ctes)
            + "\nSELECT\n  "
            + ",\n  ".join(final_cols)
            + f"\nFROM {base_cte}\n"
            + ("\n".join(join_clauses) + "\n" if join_clauses else "")
            + f"ORDER BY {order_col} DESC\n"
            + f"LIMIT {int(limit)}"
        )
        return sql, params, "chasm_conformed_ctes"

    def execute(
        self,
        measures: list[str],
        dimensions: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        order_by: str | None = None,
        limit: int = 20,
        use_short_query_mode: bool = False,
        use_query_cache: bool = False,
    ) -> dict[str, Any]:
        sql, params, strategy = self.build_sql(
            measures=measures,
            dimensions=dimensions,
            filters=filters,
            order_by=order_by,
            limit=limit,
        )
        mode = "JOB_CREATION_OPTIONAL" if use_short_query_mode else "JOB_CREATION_REQUIRED"
        client = bigquery.Client(project=self.project_id, default_job_creation_mode=mode)
        job_config = bigquery.QueryJobConfig(
            use_query_cache=use_query_cache,
            query_parameters=params,
        )
        t0 = time.perf_counter()
        if use_short_query_mode:
            iterator = client.query_and_wait(sql, job_config=job_config)
            rows = [dict(r) for r in iterator]
            elapsed_ms = round((time.perf_counter() - t0) * 1000)
            return {
                "strategy": strategy,
                "sql": sql,
                "params": [(p.name, p.value if hasattr(p, "value") else p.values) for p in params],
                "mode": mode,
                "job_id": iterator.job_id,
                "query_id": iterator.query_id,
                "latency_ms": elapsed_ms,
                "bytes_processed": None,
                "rows": rows,
            }

        job = client.query(sql, job_config=job_config)
        rows = [dict(r) for r in job.result()]
        elapsed_ms = round((time.perf_counter() - t0) * 1000)
        return {
            "strategy": strategy,
            "sql": sql,
            "params": [(p.name, p.value if hasattr(p, "value") else p.values) for p in params],
            "mode": mode,
            "job_id": job.job_id,
            "query_id": job.job_id,
            "latency_ms": elapsed_ms,
            "bytes_processed": job.total_bytes_processed,
            "rows": rows,
        }


def print_table(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("  (no rows)")
        return
    cols = list(rows[0].keys())
    widths = {c: max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in cols}
    header = " | ".join(c.ljust(widths[c]) for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    print(f"  {header}")
    print(f"  {sep}")
    for r in rows:
        print("  " + " | ".join(str(r.get(c, "")).ljust(widths[c]) for c in cols))


def main() -> None:
    parser = argparse.ArgumentParser(description="BigQuery Native Semantic Query Builder Demo")
    parser.add_argument(
        "--project",
        default=os.environ.get("GCP_PROJECT_ID"),
        help="GCP project ID (or set GCP_PROJECT_ID env var)",
    )
    parser.add_argument("--dataset", default=os.environ.get("BQ_DATASET", "ecommerce_semantic_demo"))
    args = parser.parse_args()
    if not args.project or args.project == "<YOUR_GCP_PROJECT>":
        raise SystemExit("Please pass --project <YOUR_GCP_PROJECT> or set GCP_PROJECT_ID.")

    qb = SemanticQueryBuilder(project_id=args.project, dataset_id=args.dataset)

    demos = [
        (
            "1) Single-Branch Pruned + Parameterized + Short Query Mode (Orders by Country)",
            dict(
                measures=["order_count", "ordered_units", "order_return_rate"],
                dimensions=["user_country"],
                filters={"user_country": ["United States", "United Kingdom", "Germany"]},
                use_short_query_mode=True,
            ),
        ),
        (
            "2) 4-Hop Nested 1:N Fan-Out (Orders + OrderItems + Products by Distribution Center)",
            dict(
                measures=[
                    "order_count",
                    "line_item_count",
                    "gross_revenue",
                    "average_order_value",
                    "catalog_margin_pct",
                ],
                dimensions=["distribution_center"],
                order_by="gross_revenue",
                limit=5,
                use_short_query_mode=False,
            ),
        ),
        (
            "3) Chasm Trap Auto-Split (Users + Orders + OrderItems + Sessions by Acquisition Channel)",
            dict(
                measures=[
                    "user_count",
                    "order_count",
                    "gross_revenue",
                    "session_count",
                    "session_events",
                ],
                dimensions=["user_traffic_source"],
                order_by="gross_revenue",
                limit=5,
                use_short_query_mode=False,
            ),
        ),
    ]

    for title, kwargs in demos:
        print(f"\n{'=' * 88}\n{title}\n{'=' * 88}")
        res = qb.execute(**kwargs)
        print(f"Strategy : {res['strategy']} | Mode: {res['mode']}")
        print(f"Latency  : {res['latency_ms']} ms | Job ID: {res['job_id']} | Query ID: {res['query_id']}")
        if res["bytes_processed"] is not None:
            print(f"Scanned  : {res['bytes_processed']:,} bytes ({res['bytes_processed'] / (1024**2):.2f} MiB)")
        if res["params"]:
            print(f"Params   : {res['params']}")
        print("\nGenerated SQL:")
        print(res["sql"])
        print("\nResults:")
        print_table(res["rows"])


if __name__ == "__main__":
    main()
