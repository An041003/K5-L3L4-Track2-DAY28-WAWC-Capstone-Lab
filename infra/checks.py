"""Live checks for the shared stack and the isolated platform project."""

import base64
import json
import time
from urllib.error import HTTPError
from urllib.parse import urlencode

JOBS = {
    "prometheus",
    "qdrant",
    "sandbox-runner",
    "pipeline",
    "agent-api",
    "mcp-knowledge",
    "mcp-actions",
    "mcp-data",
    "research-agent",
    "litellm",
}
CORE = {
    "postgres",
    "minio",
    "kafka",
    "qdrant",
    "connect",
    "redis",
    "clickhouse",
    "langfuse-web",
    "langfuse-worker",
    "grafana",
    "prometheus",
    "sandbox-runner",
}


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def basic(user, secret):
    return {
        "Authorization": "Basic "
        + base64.b64encode(f"{user}:{secret}".encode()).decode()
    }


def states(dc):
    data = dc(
        "ps", "-a", "--format", "json", capture_output=True, encoding="utf-8"
    ).stdout
    if data.lstrip().startswith("["):
        return json.loads(data)
    return [json.loads(x) for x in data.splitlines() if x.strip()]


def verify(dc, req, env, isolated=False):
    expected = (
        CORE
        if isolated
        else CORE | (JOBS - CORE) | {"airflow", "airflow-scheduler", "vllm-embedding"}
    )
    running = {
        r["Service"]
        for r in states(dc)
        if r["State"] == "running"
        and (r.get("Health") == "healthy" or r["Service"] == "qdrant")
    }
    check(
        expected <= running,
        "Missing or unhealthy: " + ", ".join(sorted(expected - running)),
    )
    q = "http://127.0.0.1:28107/collections"
    try:
        req(q)
    except HTTPError as exc:
        check(exc.code in (401, 403), "Unexpected Qdrant auth error")
    else:
        raise RuntimeError("Qdrant allowed anonymous access")
    req(q, headers={"api-key": env["QDRANT_API_KEY"]})
    pg = dc(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "postgres",
        "-d",
        "capstone",
        "-Atc",
        "SELECT current_setting('wal_level'), extname FROM pg_extension WHERE extname='vector'",
        capture_output=True,
        encoding="utf-8",
    )
    check(
        pg.stdout.strip() == "logical|vector", "Postgres logical WAL or vector missing"
    )
    print(f"{len(expected)} services ready, Qdrant authentication and Postgres OK")
    connectors = req("http://127.0.0.1:28115/connectors?expand=status")
    if not isolated:
        check(
            any(
                c["status"]["connector"]["state"] == "RUNNING"
                and c["status"]["tasks"]
                and all(t["state"] == "RUNNING" for t in c["status"]["tasks"])
                for c in connectors.values()
            ),
            "No running CDC connector",
        )
        check(
            req("http://127.0.0.1:28102/health")["scheduler"]["status"] == "healthy",
            "Airflow scheduler unavailable",
        )
        req(
            "http://127.0.0.1:28116/publication",
            headers={"Authorization": "Bearer " + env["PIPELINE_TOKEN"]},
        )
        req("http://127.0.0.1:28111/.well-known/agent-card.json")
    dc(
        "exec",
        "-T",
        "prometheus",
        "promtool",
        "check",
        "config",
        "/etc/prometheus/prometheus.yml",
    )
    prom = "http://127.0.0.1:28106/api/v1/"
    wanted = JOBS & expected
    for _ in range(15):
        active = req(prom + "targets")["data"]["activeTargets"]
        up = {x["labels"]["job"] for x in active if x["health"] == "up"}
        groups = req(prom + "rules")["data"]["groups"]
        rules = [r for g in groups if g["name"] == "day28-slo" for r in g["rules"]]
        if wanted <= up and len(rules) == 7 and all(r["health"] == "ok" for r in rules):
            break
        time.sleep(2)
    print(
        f"Prometheus {len(up)}/{len(active)} UP. Missing: {', '.join(sorted(JOBS - up)) or 'none'}"
    )
    check(
        len(active) == 10
        and {t["labels"]["job"] for t in active} == JOBS
        and wanted <= up,
        "Prometheus targets mismatch",
    )
    check(
        len(rules) == 7 and all(r["health"] == "ok" for r in rules),
        "SLO rules unavailable",
    )
    graf = "http://127.0.0.1:28105/api/"
    auth = basic("admin", env["GRAFANA_ADMIN_PASSWORD"])
    check(
        req(graf + "datasources/uid/day28-prom/health", headers=auth)["status"] == "OK",
        "Grafana datasource unhealthy",
    )
    panels = req(graf + "dashboards/uid/day28-capstone", headers=auth)["dashboard"][
        "panels"
    ]
    populated = 0
    for panel in panels:
        expr = panel["targets"][0]["expr"]
        result = req(prom + "query?" + urlencode({"query": expr}))["data"]["result"]
        populated += any(x["value"][1] not in ("NaN", "+Inf", "-Inf") for x in result)
    print(f"Grafana {len(panels)} queries valid, {populated} with current samples")
    check(len(panels) >= 12 and populated > 0, "Grafana dashboard incomplete")
    lf = "http://127.0.0.1:28109/api/public/"
    auth = basic(env["LANGFUSE_PUBLIC_KEY"], env["LANGFUSE_SECRET_KEY"])
    projects = req(lf + "projects", headers=auth)["data"]
    check(any(x["id"] == "day28-project" for x in projects), "Langfuse project missing")
    req(lf + "traces?limit=1", headers=auth)
    print("Langfuse project and authenticated trace API ready")
    if not isolated:
        check(
            populated >= 12,
            "Fewer than 12 populated panels. Generate real traffic and retry.",
        )
