from pathlib import Path

import duckdb

DB_PATH = Path("sales_warehouse.duckdb")


def initdb(db_path: Path | str = DB_PATH, fact_rows: int = 1_000_000):
    conn = duckdb.connect(str(db_path))

    conn.execute("""
        CREATE OR REPLACE TABLE dim_date AS
        SELECT
            CAST(strftime(d, '%Y%m%d') AS INTEGER) AS date_key,
            d AS full_date,
            year(d) AS year,
            quarter(d) AS quarter,
            month(d) AS month,
            monthname(d) AS month_name,
            day(d) AS day,
            dayofweek(d) AS weekday,
            dayname(d) AS weekday_name,
            dayofweek(d) IN (0,6) AS is_weekend
        FROM generate_series(DATE '2020-01-01', DATE '2025-12-31', INTERVAL 1 DAY) t(d)
    """)
    conn.execute("""
        CREATE OR REPLACE TABLE dim_customer AS
        SELECT
            row_number() OVER () AS customer_key,
            'CUST-' || row_number() OVER () AS customer_id,

            ['John','Jane','Mike','Sara','Alex','Chris'][CAST(random()*6 AS INT)+1] AS first_name,
            ['Smith','Johnson','Brown','Lee','Garcia','Martinez'][CAST(random()*6 AS INT)+1] AS last_name,
            ['M','F'][CAST(random()*2 AS INT)+1] AS gender,

            DATE '1960-01-01' + CAST(random()*20000 AS INT) AS birth_date,

            ['Houston','Dallas','Austin','Chicago','NYC'][CAST(random()*5 AS INT)+1] AS city,
            ['TX','IL','NY'][CAST(random()*3 AS INT)+1] AS state,
            'USA' AS country,

            ['Consumer','Corporate','SMB'][CAST(random()*3 AS INT)+1] AS segment

        FROM range(50000)
    """)

    conn.execute("""
        CREATE OR REPLACE TABLE dim_product AS
        SELECT
            row_number() OVER () AS product_key,
            'PROD-' || row_number() OVER () AS product_id,
            'Product ' || row_number() OVER () AS product_name,

            ['Electronics','Clothing','Home','Sports'][CAST(random()*4 AS INT)+1] AS category,
            ['A','B','C','D'][CAST(random()*4 AS INT)+1] AS subcategory,
            ['Nike','Apple','Sony','Samsung'][CAST(random()*4 AS INT)+1] AS brand

        FROM range(2000)
    """)

    conn.execute("""
        CREATE OR REPLACE TABLE dim_store AS
        SELECT
            row_number() OVER () AS store_key,
            'STORE-' || row_number() OVER () AS store_id,
            'Store ' || row_number() OVER () AS store_name,

            ['Houston','Dallas','Austin','Denver','LA'][CAST(random()*5 AS INT)+1] AS city,
            ['TX','CO','CA'][CAST(random()*3 AS INT)+1] AS state,
            ['South','West'][CAST(random()*2 AS INT)+1] AS region

        FROM range(200)
    """)

    conn.execute("""
        CREATE OR REPLACE TABLE dim_channel AS
        SELECT *
        FROM (VALUES
            (1,'Online'),
            (2,'Retail'),
            (3,'Partner')
        ) t(channel_key, channel_name)
    """)

    conn.execute(f"""
        CREATE OR REPLACE TABLE fact_sales AS
        WITH base AS (
            SELECT
                row_number() OVER () AS sales_key,
                'ORD-' || CAST(random()*1000000 AS INT) AS order_id,
                CAST(random()*5 AS INT)+1 AS line_number,

                (SELECT date_key FROM dim_date ORDER BY random() LIMIT 1) AS date_key,
                (SELECT customer_key FROM dim_customer ORDER BY random() LIMIT 1) AS customer_key,
                (SELECT product_key FROM dim_product ORDER BY random() LIMIT 1) AS product_key,
                (SELECT store_key FROM dim_store ORDER BY random() LIMIT 1) AS store_key,
                (SELECT channel_key FROM dim_channel ORDER BY random() LIMIT 1) AS channel_key,

                CAST(random()*5 AS INT)+1 AS quantity,
                round(random()*100,2) AS unit_price,
                round(random()*0.3,2) AS discount

            FROM range({fact_rows})
        )
        SELECT
            *,
            quantity * unit_price * (1-discount) AS net_sales,
            quantity * unit_price * (0.5 + random()*0.3) AS cost,
            quantity * unit_price * (1-discount)
              - quantity * unit_price * (0.5 + random()*0.3) AS profit
        FROM base
    """)

    # View 1
    print("View 1")
    conn.execute("""
    CREATE OR REPLACE VIEW v_sales_performance AS
    WITH base AS (
        SELECT f.sales_key,d.year,d.month,p.category,s.region,f.net_sales,f.profit
        FROM fact_sales f
        JOIN dim_date d USING(date_key)
        JOIN dim_product p USING(product_key)
        JOIN dim_store s USING(store_key)
    ),
    agg AS (
        SELECT year,month,category,region,
               SUM(net_sales) revenue,
               SUM(profit) profit
        FROM base GROUP BY ALL
    )
    SELECT *,
           SUM(revenue) OVER(PARTITION BY category ORDER BY year,month) running_revenue,
           RANK() OVER(PARTITION BY region ORDER BY revenue DESC) regional_rank
    FROM agg
    """)

    # View 2
    #
    print("View 2")
    conn.execute("""
    CREATE OR REPLACE VIEW v_customer_value AS
    WITH cust_sales AS (
        SELECT c.customer_key,c.segment,
               SUM(f.net_sales) total_sales,
               COUNT(DISTINCT f.order_id) orders
        FROM fact_sales f
        JOIN dim_customer c USING(customer_key)
        GROUP BY ALL
    ),
    bench AS (
        SELECT segment,AVG(total_sales) avg_segment_sales
        FROM cust_sales GROUP BY segment
    )
    SELECT cs.*,
           (SELECT avg_segment_sales FROM bench b WHERE b.segment=cs.segment) segment_avg,
           cs.total_sales/NULLIF(cs.orders,0) avg_order_value
    FROM cust_sales cs
    """)

    # View 3
    #
    print("View 3")
    conn.execute("""
        CREATE OR REPLACE VIEW v_product_distribution AS
        WITH agg AS (
            SELECT
                p.category,
                p.brand,
                SUM(f.quantity) AS units_sold,
                SUM(f.net_sales) AS revenue
            FROM fact_sales f
            JOIN dim_product p USING(product_key)
            GROUP BY p.category, p.brand
        )
        SELECT
            *,
            PERCENT_RANK() OVER(
                PARTITION BY category
                ORDER BY revenue
            ) AS pct_rank,
            NTILE(10) OVER(
                PARTITION BY category
                ORDER BY revenue
            ) AS decile
        FROM agg
    """)

    # View 4
    #
    print("View 4")
    conn.execute("""
    CREATE OR REPLACE VIEW v_store_efficiency AS
    SELECT s.store_key,s.region,
           stats.avg_ticket,
           stats.orders,
           stats.revenue
    FROM dim_store s
    LEFT JOIN LATERAL (
        SELECT AVG(net_sales) avg_ticket,
               COUNT(*) orders,
               SUM(net_sales) revenue
        FROM fact_sales f
        WHERE f.store_key=s.store_key
    ) stats ON TRUE
    """)

    # View 5
    #
    print("View 5")
    conn.execute("""
    CREATE OR REPLACE VIEW v_channel_mix AS
    WITH base AS (
        SELECT ch.channel_name,d.year,
               CASE
                   WHEN f.net_sales<50 THEN 'LOW'
                   WHEN f.net_sales<200 THEN 'MID'
                   ELSE 'HIGH'
               END bucket,
               f.net_sales
        FROM fact_sales f
        JOIN dim_channel ch USING(channel_key)
        JOIN dim_date d USING(date_key)
    ),
    agg AS (
        SELECT channel_name,year,bucket,SUM(net_sales) revenue
        FROM base GROUP BY ALL
    )
    SELECT *,
           revenue/SUM(revenue) OVER(PARTITION BY channel_name,year) pct_mix
    FROM agg
    """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_scan_full_fact AS
   SELECT * FROM fact_sales
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_scan_full_fact_twice AS
   SELECT *
   FROM fact_sales f1
   JOIN fact_sales f2 ON f1.sales_key = f2.sales_key
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_scan_no_filter_join AS
   SELECT *
   FROM fact_sales f
   JOIN dim_product p USING(product_key)
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_scan_late_filter AS
   SELECT *
   FROM (
       SELECT * FROM fact_sales
   ) t
   WHERE net_sales > 200
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_chain_join_disaster AS
   SELECT *
   FROM fact_sales f
   JOIN dim_date d USING(date_key)
   JOIN dim_product p USING(product_key)
   JOIN dim_store s USING(store_key)
   JOIN dim_customer c USING(customer_key)
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_join_expression AS
   SELECT *
   FROM fact_sales f
   JOIN dim_product p
   ON CAST(f.product_key AS VARCHAR) = p.product_id
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_nested_join_chain AS
   SELECT *
   FROM fact_sales f
   JOIN (
       SELECT * FROM dim_product p
       JOIN dim_store s ON p.product_key % 10 = s.store_key % 10
   ) x USING(product_key)
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_big_groupby AS
   SELECT product_key, store_key, customer_key, SUM(net_sales)
   FROM fact_sales
   GROUP BY ALL
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_nested_groupby AS
   SELECT category, SUM(total_sales)
   FROM (
       SELECT product_key, SUM(net_sales) total_sales
       FROM fact_sales
       GROUP BY product_key
   ) t
   JOIN dim_product USING(product_key)
   GROUP BY category
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_groupby_after_join AS
   SELECT category, SUM(net_sales)
   FROM fact_sales f
   JOIN dim_product p USING(product_key)
   GROUP BY category
   """)

    # -----------------------------
    # WINDOW DISASTERS
    # -----------------------------

    conn.execute("""
   CREATE OR REPLACE VIEW v_multi_window AS
   SELECT *,
          ROW_NUMBER() OVER(PARTITION BY product_key ORDER BY net_sales),
          RANK() OVER(PARTITION BY store_key ORDER BY net_sales),
          SUM(net_sales) OVER(PARTITION BY customer_key)
   FROM fact_sales
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_window_after_join AS
   SELECT *,
          ROW_NUMBER() OVER(ORDER BY net_sales)
   FROM fact_sales f
   JOIN dim_product p USING(product_key)
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_window_chain AS
   SELECT *,
          SUM(net_sales) OVER(PARTITION BY product_key),
          AVG(net_sales) OVER(PARTITION BY product_key)
   FROM fact_sales
   """)

    # -----------------------------
    # SORT DISASTERS
    # -----------------------------

    conn.execute("""
   CREATE OR REPLACE VIEW v_sort_large AS
   SELECT *
   FROM fact_sales
   ORDER BY net_sales
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_sort_after_join AS
   SELECT *
   FROM fact_sales f
   JOIN dim_product p USING(product_key)
   ORDER BY net_sales
   """)

    # -----------------------------
    # CTE DISASTERS
    # -----------------------------

    conn.execute("""
   CREATE OR REPLACE VIEW v_cte_repeat AS
   WITH base AS (
       SELECT * FROM fact_sales
   )
   SELECT *
   FROM base b1
   JOIN base b2 ON b1.sales_key = b2.sales_key
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_cte_chain AS
   WITH a AS (SELECT * FROM fact_sales),
        b AS (SELECT * FROM a),
        c AS (SELECT * FROM b),
        d AS (SELECT * FROM c)
   SELECT * FROM d
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_cte_join_chain AS
   WITH a AS (SELECT * FROM fact_sales),
        b AS (SELECT * FROM dim_product),
        c AS (SELECT * FROM dim_store)
   SELECT *
   FROM a
   JOIN b USING(product_key)
   JOIN c USING(store_key)
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_expression_join_trigger AS
   SELECT f.*, p.product_name
   FROM fact_sales f
   JOIN dim_product p
     ON CAST(f.product_key AS VARCHAR) = p.product_id
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_late_filter_trigger AS
   SELECT *
   FROM (
       SELECT f.*, p.category
       FROM fact_sales f
       JOIN dim_product p
         ON f.product_key = p.product_key
   ) t
   WHERE t.net_sales > 500
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_join_fanout_trigger AS
   SELECT *
   FROM fact_sales f
   JOIN dim_product p
     ON (f.product_key % 10) = (p.product_key % 10)
   """)

    conn.execute("""
   CREATE OR REPLACE VIEW v_join_fanout_extreme AS
   SELECT *
   FROM fact_sales f
   JOIN dim_product p ON TRUE
   """)

    conn.close()


def capture_explain_plans(db_path="sales_warehouse.duckdb"):
    from datetime import datetime

    import duckdb

    conn = duckdb.connect(db_path)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS explain_raw (
            view_name TEXT,
            captured_at TIMESTAMP,
            explain_json TEXT
        )
    """)

    conn.execute("DELETE FROM explain_raw")

    views = conn.execute("""
        SELECT table_name
        FROM information_schema.views
        WHERE table_schema NOT IN ('information_schema', 'pg_catalog')
            AND table_name LIKE 'v_%'
        ORDER BY table_name
    """).fetchall()

    if not views:
        print("No views found starting with v_")
        conn.close()
        return

    print(f"Capturing EXPLAIN JSON for {len(views)} views")

    for (view_name,) in views:
        print(f"Capturing EXPLAIN JSON for {view_name}")

        try:
            rows = conn.execute(f"""
                EXPLAIN (FORMAT JSON)
                SELECT * FROM {view_name}
            """).fetchall()

            # DuckDB returns rows like:
            # [('physical_plan', '[ ...json... ]')]
            if not rows or len(rows[0]) < 2:
                print(f"⚠️  No explain output for {view_name}")
                continue

            explain_json = rows[0][1]

            if not explain_json:
                print(f"⚠️  Empty explain JSON for {view_name}")
                continue

            conn.execute(
                """
                INSERT INTO explain_raw (view_name, captured_at, explain_json)
                VALUES (?, ?, ?)
            """,
                [view_name, datetime.now(), explain_json],
            )

        except Exception as e:
            print(f"❌ Failed for {view_name}: {e}")

    conn.close()


def flatten_explain_plans(db_path="sales_warehouse.duckdb"):
    import json

    import duckdb

    conn = duckdb.connect(db_path)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS explain_operators (
            view_name TEXT,
            operator_id BIGINT,
            parent_operator_id BIGINT,
            depth INTEGER,
            operator_name TEXT,
            est_cardinality DOUBLE,
            act_cardinality DOUBLE,
            extra_info TEXT
        )
    """)

    conn.execute("DELETE FROM explain_operators")

    plans = conn.execute("""
        SELECT view_name, explain_json
        FROM explain_raw
    """).fetchall()

    operator_counter = 0

    def walk(node, view_name, parent_id=None, depth=0):
        nonlocal operator_counter

        operator_counter += 1
        op_id = operator_counter

        conn.execute(
            """
            INSERT INTO explain_operators
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
            [
                view_name,
                op_id,
                parent_id,
                depth,
                node.get("name"),
                node.get("est_cardinality"),
                node.get("cardinality"),
                json.dumps(node.get("extra_info")),
            ],
        )

        for child in node.get("children", []):
            walk(child, view_name, op_id, depth + 1)

    for view_name, explain_json in plans:
        print(f"Flattening plan for {view_name}")

        # --- skip empty ---
        if not explain_json:
            print(f"⚠️  Skipping empty plan for {view_name}")
            continue

        # --- safe parse ---
        try:
            parsed = json.loads(explain_json)
        except Exception:
            print(f"⚠️  Invalid JSON for {view_name}")
            continue

        # --- DuckDB returns array ---
        if isinstance(parsed, list) and parsed:
            root = parsed[0]
        else:
            print(f"⚠️  Unexpected plan shape for {view_name}")
            continue

        walk(root, view_name)

    conn.close()


def generate_recommendations(db_path="sales_warehouse.duckdb"):
    import json

    import duckdb

    conn = duckdb.connect(db_path)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS plan_recommendations (
            view_name TEXT,
            operator_id BIGINT,
            operator_name TEXT,
            issue_type TEXT,
            severity TEXT,
            priority_score DOUBLE,
            recommendation TEXT,
            rationale TEXT,
            evidence TEXT,
            table_name TEXT
        )
    """)

    conn.execute("DELETE FROM plan_recommendations")

    df = conn.execute("SELECT * FROM explain_operators").fetchdf()

    if df.empty:
        conn.close()
        return

    df["operator_name"] = df["operator_name"].fillna("")
    df["extra_info"] = df["extra_info"].fillna("{}")

    inserts = []

    def add(view, op_id, name, issue, severity, score, rec, why, evidence, table=None):
        inserts.append(
            [view, op_id, name, issue, severity, score, rec, why, evidence, table]
        )

    for _, r in df.iterrows():
        view = r["view_name"]
        op_id = r["operator_id"]
        name = r["operator_name"]
        depth = r["depth"]

        try:
            extra = json.loads(r["extra_info"])
        except:
            extra = {}

        table = extra.get("Table")
        est = extra.get("Estimated Cardinality")

        if name == "SEQ_SCAN" and table == "fact_sales":
            add(
                view,
                op_id,
                name,
                "large_scan",
                "high",
                90,
                "Reduce fact table scan size with earlier filters.",
                "Full fact table scan dominates runtime.",
                f"estimated_rows={est}",
                table,
            )

        if name == "CROSS_PRODUCT":
            add(
                view,
                op_id,
                name,
                "cross_join",
                "critical",
                100,
                "Avoid CROSS JOIN unless intentional.",
                "Cross joins explode row counts.",
                "cross_product detected",
                None,
            )

        if name == "HASH_JOIN":
            cond = extra.get("Conditions", "")
            if any(x in cond.upper() for x in ["CAST(", "%", "+", "-", "*", "/"]):
                add(
                    view,
                    op_id,
                    name,
                    "expression_join",
                    "high",
                    92,
                    "Avoid expressions inside join conditions; precompute join keys.",
                    "Expression-based joins prevent optimizer efficiency.",
                    cond,
                    None,
                )

        if name == "HASH_JOIN":
            join_card = extra.get("Estimated Cardinality")
            children = df[(df.view_name == view) & (df.parent_operator_id == op_id)]

            if join_card and not children.empty:
                child_cards = []

                for _, c in children.iterrows():
                    try:
                        info = json.loads(c.extra_info)
                        val = info.get("Estimated Cardinality")
                        if val:
                            child_cards.append(float(val))
                    except:
                        pass

                if child_cards:
                    biggest_child = max(child_cards)

                    try:
                        fanout = float(join_card) / biggest_child
                        if fanout > 5:
                            add(
                                view,
                                op_id,
                                name,
                                "join_fanout",
                                "critical",
                                100,
                                "Investigate join keys and aggregate before joining.",
                                "Join produces significantly more rows than inputs.",
                                f"fanout_ratio={fanout:.2f}",
                                None,
                            )
                    except:
                        pass

        if name == "FILTER":
            parent = df[
                (df.view_name == view) & (df.operator_id == r.parent_operator_id)
            ]

            if not parent.empty:
                parent_name = parent.iloc[0]["operator_name"]

                if parent_name in ("HASH_JOIN", "CROSS_PRODUCT"):
                    add(
                        view,
                        op_id,
                        name,
                        "late_filter",
                        "high",
                        90,
                        "Push filters before joins to reduce intermediate rows.",
                        "Filtering after joins wastes compute.",
                        extra.get("Expression"),
                        None,
                    )

        if name == "CTE_SCAN":
            add(
                view,
                op_id,
                name,
                "cte_duplication",
                "high",
                85,
                "Materialize CTE or rewrite to avoid repeated scans.",
                "Repeated CTE scans increase compute.",
                "cte_scan detected",
                None,
            )

        if name == "HASH_JOIN":
            join_count = len(
                df[(df.view_name == view) & (df.operator_name == "HASH_JOIN")]
            )
            if join_count >= 3:
                add(
                    view,
                    op_id,
                    name,
                    "join_chain",
                    "high",
                    88,
                    "Filter or aggregate before joining dimensions.",
                    "Join-heavy plans often process unnecessary rows.",
                    f"join_count={join_count}",
                    None,
                )

        if "GROUP_BY" in name:
            add(
                view,
                op_id,
                name,
                "heavy_groupby",
                "medium",
                65,
                "Reduce grouping keys or pre-filter input.",
                "Large aggregations are compute-heavy.",
                f"estimated_rows={est}",
                None,
            )

        if "GROUP_BY" in name:
            parent = df[
                (df.view_name == view) & (df.operator_id == r.parent_operator_id)
            ]

            if not parent.empty and parent.iloc[0]["operator_name"] == "HASH_JOIN":
                add(
                    view,
                    op_id,
                    name,
                    "group_after_join",
                    "medium",
                    65,
                    "Aggregate before joining large tables where possible.",
                    "Grouping after joins increases compute cost.",
                    "group_after_join detected",
                    None,
                )

        if name == "WINDOW":
            add(
                view,
                op_id,
                name,
                "window_heavy",
                "medium",
                60,
                "Pre-aggregate before applying window functions.",
                "Window functions often require large sorts.",
                "window operator",
                None,
            )

        if name == "WINDOW":
            parent = df[
                (df.view_name == view) & (df.operator_id == r.parent_operator_id)
            ]

            if not parent.empty and parent.iloc[0]["operator_name"] == "HASH_JOIN":
                add(
                    view,
                    op_id,
                    name,
                    "window_after_join",
                    "medium",
                    60,
                    "Apply window functions after aggregation where possible.",
                    "Windows after joins often process unnecessary rows.",
                    "window_after_join detected",
                    None,
                )

        if name == "ORDER_BY":
            add(
                view,
                op_id,
                name,
                "sort_pressure",
                "medium",
                60,
                "Avoid sorting large intermediate results.",
                "Sorting large sets can dominate runtime.",
                extra.get("Order By"),
                None,
            )

        if name == "SEQ_SCAN" and table and table.startswith("dim_"):
            if extra.get("Filters"):
                add(
                    view,
                    op_id,
                    name,
                    "redundant_dim_join",
                    "medium",
                    55,
                    "Consider removing small dimension joins when filtered to one row.",
                    "Tiny filtered dimension joins often add overhead.",
                    extra.get("Filters"),
                    table,
                )

        if name == "PROJECTION" and depth >= 6:
            add(
                view,
                op_id,
                name,
                "projection_churn",
                "low",
                30,
                "Collapse unnecessary SELECT layers.",
                "Deep projection chains add complexity without benefit.",
                f"depth={depth}",
                None,
            )

    conn.executemany(
        """
        INSERT INTO plan_recommendations
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """,
        inserts,
    )

    conn.close()


if __name__ == "__main__":
    initdb()
    capture_explain_plans()
    flatten_explain_plans()
    # score_plan()
    generate_recommendations()
    print("Sales warehouse created + populated.")
