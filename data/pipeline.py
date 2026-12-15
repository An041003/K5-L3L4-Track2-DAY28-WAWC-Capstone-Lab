import hmac
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

import psycopg
import pyarrow.compute as pc
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest
from pydantic import BaseModel, Field

import cdc
import knowledge
import transforms as tr
from lake import Lake

lake = Lake()
writer = threading.Lock()
steps_metric = Counter("day28_pipeline_steps", "Step outcomes", ["step", "outcome"])
gold_metric = Gauge("day28_pipeline_gold_version", "Published account_facts Delta version")
published_metric = Gauge("day28_pipeline_published_seconds", "Publication Unix timestamp")
delay_metric = Gauge("day28_pipeline_cdc_delay_seconds", "Delay from latest source event to publication")


def gauges(manifest):
    gold_metric.set(manifest["gold_version"])
    published_metric.set(datetime.fromisoformat(manifest["published_at"]).timestamp())
    delay_metric.set(manifest["cdc_delay"])


@asynccontextmanager
async def lifespan(app):
    lake.bootstrap()
    if manifest := lake.get("manifests/latest.json"):
        gauges(manifest)
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def auth(token: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False))):
    if token is None or not hmac.compare_digest(token.credentials.encode(), os.environ["PIPELINE_TOKEN"].encode()):
        raise HTTPException(401, "Bearer token required")


@app.get("/health")
def health():
    return {"status": "ok"}


def metrics_auth(token: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False))):
    expected=os.environ.get('METRICS_TOKEN')
    if expected and token and hmac.compare_digest(token.credentials.encode(),expected.encode()):
        return
    return auth(token)


@app.get("/metrics", dependencies=[Depends(metrics_auth)])
def metrics():
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


def publish(lake):
    stage = lake.get("state/gold.json")
    silver = tr.validated(lake, "cdc", tr.TABLES)
    if not stage or silver != stage["silver"] or lake.version("bronze/cdc") != stage["bronze_version"]:
        raise tr.ContractViolation({"gold_pending": 1})
    version = stage["versions"]["account_facts"]
    if lake.get("manifests/latest.json", {}).get("gold_version") == version:
        return dict(changed=False, rows=0)
    facts = lake.read("gold/account_facts", version).to_pylist()
    with psycopg.connect(host=os.environ["PGHOST"], dbname="capstone", user="ingest",
                         password=os.environ["INGEST_DB_PASSWORD"]) as conn, conn.cursor() as cur:
        cur.executemany("""
            INSERT INTO serving.account_features VALUES
              (%(account_id)s,%(display_name)s,%(region)s,%(credit_vnd)s,%(confirmed_orders)s,
               %(confirmed_total_vnd)s,%(open_requests)s,%(gold_version)s)
            ON CONFLICT (account_id) DO UPDATE SET
              display_name=excluded.display_name, region=excluded.region, credit_vnd=excluded.credit_vnd,
              confirmed_orders=excluded.confirmed_orders, confirmed_total_vnd=excluded.confirmed_total_vnd,
              open_requests=excluded.open_requests, gold_version=excluded.gold_version
        """, ({**row, "gold_version": version} for row in facts))
        cur.execute("DELETE FROM serving.account_features WHERE gold_version <> %s", (version,))
    last_ms = pc.max(lake.read("bronze/cdc", stage["bronze_version"])["source_ms"]).as_py()
    manifest = dict(gold_version=version, region_version=stage["versions"]["region_summary"],
                    bronze_version=stage["bronze_version"], published_at=datetime.now(timezone.utc).isoformat(),
                    cdc_delay=max(0, time.time()-last_ms/1000))
    lake.put("manifests/latest.json", manifest)
    gauges(manifest)
    return dict(changed=True, rows=len(facts), **manifest)


STEPS = {
    "bronze": (cdc.bronze, list(cdc.TOPICS), ["bronze/cdc"]),
    "silver": (tr.silver, ["bronze/cdc"], ["silver/"+n for n in tr.TABLES]),
    "contract": (None, ["silver/"+n for n in tr.TABLES], ["contracts/cdc"]),
    "gold": (tr.gold, ["silver/"+n for n in tr.TABLES], ["gold/"+n for n in tr.GOLD]),
    "publish": (publish, ["gold/account_facts", "gold/region_summary"], ["serving.account_features", "manifests/latest.json"]),
    "docs_bronze": (knowledge.docs_bronze, ["documents.json"], ["bronze/documents"]),
    "docs_silver": (knowledge.docs_silver, ["bronze/documents"], ["silver/documents"]),
    "docs_contract": (None, ["silver/documents"], ["contracts/documents"]),
    "docs_embed": (knowledge.docs_embed, ["silver/documents"], ["qdrant/docs"])
}


def lineage(step, kind, run, airflow_id, rows=None):
    now = datetime.now(timezone.utc)
    _, inputs, outputs = STEPS[step]
    source = "urn:vin-day28:pipeline"
    def dataset(name):
        return {"name": name, "namespace": "vin-day28"}
    event = dict(eventTime=now.isoformat(), eventType=kind, producer=source,
                 schemaURL="https://openlineage.io/spec/2-0-2/OpenLineage.json#/$defs/RunEvent",
                 run={"runId": run}, job={"name": step, "namespace": "vin-day28"},
                 inputs=[dataset(n) for n in inputs], outputs=[dataset(n) for n in outputs],
                 airflow_run_id=airflow_id)
    if rows is not None:
        for output in event["outputs"]:
            name = output["name"]
            count = rows
            if name.startswith(("gold/", "silver/", "bronze/")) and (version := lake.version(name)) >= 0:
                output["facets"] = {"version": {"_producer": source,
                    "_schemaURL": "https://openlineage.io/spec/facets/1-0-0/DatasetVersionDatasetFacet.json",
                    "datasetVersion": str(version)}}
                if name.startswith(("gold/", "silver/")):
                    count = len(lake.read(name, version))
            elif name == "manifests/latest.json" or name.startswith("contracts/"):
                count = 1
            output["outputFacets"] = {"outputStatistics": {"_producer": source,
                "_schemaURL": "https://openlineage.io/spec/facets/1-0-2/OutputStatisticsOutputDatasetFacet.json",
                "rowCount": count}}
    lake.put(f"lineage/{now:%Y%m%d}/{now:%H%M%S%f}-{run}-{kind}.json", event)


class StepRequest(BaseModel):
    airflow_run_id: str = Field(min_length=1, max_length=300)


@app.post("/steps/{step}", dependencies=[Depends(auth)])
def execute(step: str, request: StepRequest):
    if step not in STEPS:
        raise HTTPException(404, "Unknown step")
    run = str(uuid.uuid4())
    with writer:
        lineage(step, "START", run, request.airflow_run_id)
        try:
            func = STEPS[step][0]
            result = func(lake) if func else tr.check(lake, "cdc" if step == "contract" else "documents", run)
            lineage(step, "COMPLETE", run, request.airflow_run_id, result["rows"])
        except Exception as error:
            steps_metric.labels(step, "error").inc()
            lineage(step, "FAIL", run, request.airflow_run_id)
            if isinstance(error, tr.ContractViolation):
                raise HTTPException(422, {"message": "Silver contract failed", "failed": error.args[0]}) from error
            raise
    steps_metric.labels(step, "ok").inc()
    return result


@app.get("/publication", dependencies=[Depends(auth)])
def publication():
    manifest = lake.get("manifests/latest.json")
    if not manifest:
        raise HTTPException(404, "Gold has not been published")
    return manifest


@app.get("/facts/{account_id}", dependencies=[Depends(auth)])
def fact(account_id: str):
    version = publication()["gold_version"]
    table = lake.read("gold/account_facts", version)
    rows = table.filter(pc.equal(table["account_id"], account_id)).to_pylist()
    if not rows:
        raise HTTPException(404, "Unknown account")
    return {**rows[0], "gold_version": version}


@app.get("/gold/{view}", dependencies=[Depends(auth)])
def query(view: Literal["region_summary", "account_facts"]):
    manifest = publication()
    version = manifest["gold_version" if view == "account_facts" else "region_version"]
    return dict(gold_version=manifest["gold_version"], rows=lake.read("gold/"+view, version).to_pylist())


@app.get("/tables", dependencies=[Depends(auth)])
def tables():
    names = ["bronze/cdc", "bronze/documents", "silver/documents"]
    names += ["silver/"+n for n in tr.TABLES] + ["gold/"+n for n in tr.GOLD]
    return {n: dict(version=v, rows=len(lake.read(n, v))) for n in names if (v := lake.version(n)) >= 0}


@app.get("/lineage/events", dependencies=[Depends(auth)])
def events(limit: int = Query(default=10, ge=1, le=100)):
    keys = sorted(lake.keys("lineage/"), reverse=True)[:limit]
    return {"events": [lake.get(key) for key in keys]}
