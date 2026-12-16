"""Read-only reconciliation of a published lab snapshot and its contract failures."""
import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))
from lake import Lake


def reconcile(lake):
    manifest = lake.get("manifests/latest.json")
    stage = lake.get("state/gold.json")
    if not manifest or not stage or stage["bronze_version"] != manifest["bronze_version"] or (
        stage["versions"] != {"account_facts": manifest["gold_version"], "region_summary": manifest["region_version"]}
    ):
        raise RuntimeError("No matching publication and Gold stage. Retry after publish.")

    # Use the Silver versions that generated the publication, even if a newer batch failed.
    silver = {name: lake.read("silver/" + name, v).to_pylist() for name, v in stage["silver"].items()}
    facts = {}
    for a in silver["accounts"]:
        facts[a["id"]] = dict(account_id=a["id"], display_name=a["display_name"], region=a["region"],
                              credit_vnd=a["credit_vnd"], confirmed_orders=0, confirmed_total_vnd=0, open_requests=0)
    for order in silver["orders"]:
        if order["status"] in ("confirmed", "paid"):
            row = facts[order["account_id"]]
            row["confirmed_orders"] += 1
            row["confirmed_total_vnd"] += order["amount_vnd"]
    for request in silver["credit_requests"]:
        if request["status"] == "submitted":
            facts[request["account_id"]]["open_requests"] += 1

    regions = {}
    for row in facts.values():
        region = regions.setdefault(row["region"], dict(region=row["region"], accounts=0, credit_vnd=0,
                                    confirmed_orders=0, confirmed_total_vnd=0, open_requests=0))
        region["accounts"] += 1
        for field in ("credit_vnd", "confirmed_orders", "confirmed_total_vnd", "open_requests"):
            region[field] += row[field]

    for name, key, expected in (("account_facts", "account_id", facts), ("region_summary", "region", regions)):
        rows = lake.read("gold/" + name, stage["versions"][name]).to_pylist()
        if len(rows) != len(expected) or {r[key]: r for r in rows} != expected:
            raise AssertionError(f"{name} differs from recomputed Silver values")

    bronze = lake.read("bronze/cdc", manifest["bronze_version"]).to_pylist()
    offsets = {(r["topic"], r["partition_id"], r["offset_id"]) for r in bronze}
    if len(offsets) != len(bronze):
        raise AssertionError("Duplicate Bronze offsets")
    sample = facts[min(facts)]
    return dict(publication=manifest, bronze_events=len(bronze), unique_offsets=len(offsets),
                operations=Counter(r["op"] for r in bronze), silver_versions=stage["silver"],
                silver_rows={k: len(v) for k, v in silver.items()}, matched_accounts=len(facts),
                matched_regions=len(regions), sample=sample,
                totals={key: sum(r[key] for r in facts.values())
                        for key in ("confirmed_orders", "confirmed_total_vnd", "open_requests")})


def inspect_lineage(lake):
    events = [lake.get(k) for k in sorted(lake.keys("lineage/"))]
    starts = {e["run"]["runId"] for e in events if e["eventType"] == "START"}
    violations, embedded = [], []
    for event in events:
        step, kind = event["job"]["name"], event["eventType"]
        run = event["run"]["runId"]
        if step == "contract" and kind == "FAIL":
            report = lake.get(f"contracts/cdc/{run}.json")
            if not report or not report["failed"]:  # A technical error can also fail the task.
                continue
            path = f"quarantine/contracts/cdc/{run}.json"
            entry = lake.get(path)
            if run not in starts or not entry or any(entry[k] != v for k, v in report.items()):
                raise AssertionError(f"Incomplete contract evidence for {run}")
            violations.append(dict(airflow_run_id=event["airflow_run_id"], failed_at=event["eventTime"],
                                   quarantine=path, versions=report["versions"], failed=report["failed"]))
        if step == "docs_embed" and kind == "COMPLETE":
            embedded.append(event["outputs"][0]["outputFacets"]["outputStatistics"]["rowCount"])
    return dict(events=Counter(e["eventType"] for e in events), contract_violations=violations,
                embedding_failures=sum(e["job"]["name"] == "docs_embed" and e["eventType"] == "FAIL" for e in events),
                embedding_completed_rows=embedded)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".work/data.env"))
    parser.add_argument("--port", type=int, default=28103)
    args = parser.parse_args()
    config = dotenv_values(args.env_file, interpolate=False)
    os.environ.update(S3_ENDPOINT=f"http://127.0.0.1:{args.port}", MINIO_ROOT_USER="day28minio",
                      MINIO_ROOT_PASSWORD=config["MINIO_ROOT_PASSWORD"])
    lake = Lake()
    result = reconcile(lake)
    result["lineage"] = inspect_lineage(lake)
    if result["publication"] != lake.get("manifests/latest.json"):
        raise RuntimeError("Publication changed. Repeat the check when the pipeline is idle.")
    result["verified_at"] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(result, indent=2))
