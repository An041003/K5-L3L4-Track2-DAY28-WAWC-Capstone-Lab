from pathlib import Path

import duckdb
import yaml

TABLES = {
    "accounts": "display_name region segment status credit_vnd updated_at",
    "orders": "account_id amount_vnd status updated_at",
    "credit_requests": "account_id requested_vnd reason status idempotency_key updated_at"
}
GOLD = ("account_facts", "region_summary")
FACTS_SQL = """
WITH orders_by_account AS (
    SELECT account_id, count(*) AS confirmed_orders, sum(amount_vnd)::BIGINT AS confirmed_total_vnd
    FROM orders WHERE status IN ('confirmed','paid') GROUP BY account_id
), requests_by_account AS (
    SELECT account_id, count(*) AS open_requests FROM credit_requests WHERE status='submitted' GROUP BY account_id
)
SELECT a.id AS account_id, display_name, region, credit_vnd,
       coalesce(confirmed_orders,0) AS confirmed_orders,
       coalesce(confirmed_total_vnd,0) AS confirmed_total_vnd, coalesce(open_requests,0) AS open_requests
FROM accounts a LEFT JOIN orders_by_account o ON a.id=o.account_id
LEFT JOIN requests_by_account r ON a.id=r.account_id ORDER BY a.id
"""
REGIONS_SQL = """
SELECT region, count(*) AS accounts, sum(credit_vnd)::BIGINT AS credit_vnd,
       sum(confirmed_orders)::BIGINT AS confirmed_orders, sum(confirmed_total_vnd)::BIGINT AS confirmed_total_vnd,
       sum(open_requests)::BIGINT AS open_requests FROM account_facts GROUP BY region ORDER BY region
"""
CHECKS = yaml.safe_load(Path(__file__).with_name("contracts.yaml").read_text(encoding="utf-8"))


def silver(lake):
    version = lake.version("bronze/cdc")
    marker = lake.get("state/silver.json", {})
    if marker.get("source") == version:
        return dict(changed=False, rows=0)
    rows = 0
    with duckdb.connect() as db:
        db.register("events", lake.read("bronze/cdc", version))
        for table, fields in TABLES.items():
            columns = []
            for field in fields.split():
                expr = f"json_extract_string(after_json, '$.{field}')"
                if field.endswith("_vnd"):
                    expr = f"try_cast({expr} AS BIGINT)"
                if field == "updated_at":
                    expr = f"try_cast({expr} AS TIMESTAMPTZ)"
                columns.append(f"{expr} AS {field}")
            topic = ("vin.crm." if table == "accounts" else "vin.erp.") + table
            result = db.execute(f"""
                WITH ranked AS (SELECT *, row_number() OVER (PARTITION BY key_id ORDER BY offset_id DESC) AS rn
                                FROM events WHERE topic = ?)
                SELECT key_id AS id, {', '.join(columns)} FROM ranked WHERE rn=1 AND op<>'d' ORDER BY id
            """, [topic]).fetch_arrow_table()
            lake.write("silver/"+table, result)
            rows += len(result)
    lake.put("state/silver.json", dict(source=version, versions=versions(lake, TABLES, "silver")))
    return dict(changed=True, rows=rows)


def versions(lake, names, layer):
    return {name: lake.version(f"{layer}/{name}") for name in names}


def check(lake, group, run_id):
    names = TABLES if group == "cdc" else ["documents"]
    snapshot = versions(lake, names, "silver")
    with duckdb.connect() as db:
        for name, version in snapshot.items():
            db.register(name, lake.read("silver/"+name, version))
        checks = CHECKS[group]
        counts = {name: db.execute(sql).fetchone()[0] for name, sql in checks.items()}
        examples = {}
        for name, count in counts.items():
            prefix = "SELECT count(*) FROM "
            if count and checks[name].startswith(prefix):
                query = "SELECT * FROM " + checks[name].removeprefix(prefix) + " LIMIT 20"
                examples[name] = db.execute(query).fetch_arrow_table().to_pylist()
    failed = {name: count for name, count in counts.items() if count}
    report = dict(run_id=run_id, versions=snapshot, checks=counts, failed=failed)
    lake.put(f"contracts/{group}/{run_id}.json", report)
    if failed:
        lake.put(f"quarantine/contracts/{group}/{run_id}.json", {**report, "examples": examples})
        if group == "cdc":
            lake.put("state/rejected-cdc.json", lake.get("state/silver.json")["source"])
        else:
            latest = max(lake.read("bronze/documents").to_pylist(), key=lambda row: row["sequence"])
            if lake.get("state/docs-silver.json") == latest["revision"]:
                lake.put("state/docs-finished.json", latest["sequence"])
        raise ContractViolation(failed)
    lake.put(f"state/validated-{group}.json", snapshot)
    return dict(changed=False, rows=0, checks=len(counts))


class ContractViolation(Exception):
    pass


def validated(lake, group, names):
    snapshot = versions(lake, names, "silver")
    if snapshot != lake.get(f"state/validated-{group}.json"):
        raise ContractViolation({"unvalidated_silver": snapshot})
    return snapshot


def gold(lake):
    snapshot = validated(lake, "cdc", TABLES)
    source = lake.get("state/silver.json")
    if source["versions"] != snapshot or source["source"] != lake.version("bronze/cdc"):
        raise ContractViolation({"silver_incomplete": 1})
    if lake.get("state/gold.json", {}).get("silver") == snapshot:
        return dict(changed=False, rows=0)
    with duckdb.connect() as db:
        for table, version in snapshot.items():
            db.register(table, lake.read("silver/"+table, version))
        facts = db.execute(FACTS_SQL).fetch_arrow_table()
        db.register("account_facts", facts)
        regions = db.execute(REGIONS_SQL).fetch_arrow_table()
    lake.write("gold/account_facts", facts)
    lake.write("gold/region_summary", regions)
    lake.put("state/gold.json", dict(silver=snapshot, bronze_version=source["source"],
                                     versions=versions(lake, GOLD, "gold")))
    return dict(changed=True, rows=len(facts)+len(regions))
