"""Cross-platform orchestration. Never prints secret values or raw HTTP bodies."""

import argparse
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from checks import verify
from embedding import models
from init_env import init, read, write

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
PROFILES = ["core", "data", "agents", "observability"]
MODULES = [
    "data/connector.json",
    "data/Dockerfile",
    "services/litellm/config.yaml",
] + [f"services/{n}/Dockerfile" for n in ("mcp-actions", "research-agent", "agent-api")]


def sh(*args, **kw):
    return subprocess.run(args, check=True, **kw)


def dc(*args, **kw):
    extra = (
        [
            "-p",
            "day28-platform-check",
            "-f",
            "compose.yaml",
            "-f",
            "tests/platform/standalone.yaml",
        ]
        if os.environ.get("DAY28_ISOLATED") == "1"
        else []
    )
    if os.environ.get("DAY28_DATA_CHECK") == "1":
        extra = [
            "-p",
            "day28-data-integration",
            "-f",
            "compose.yaml",
            "-f",
            "tests/platform/data-integration.yaml",
        ]
    if os.environ.get("DAY28_LOW_MEMORY")=="1":
        if not extra:extra=["-f","compose.yaml"]
        extra += ["-f","compose.low-memory.yaml"]
    if kw.get("text"):
        kw.setdefault("encoding", "utf-8")
    return sh(
        "docker",
        "compose",
        *extra,
        "--env-file",
        ".env",
        "--env-file",
        ".work/gateway.env",
        *[x for p in PROFILES for x in ("--profile", p)],
        *args,
        **kw,
    )


def req(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(r, timeout=10) as f:
        raw = f.read()
        return json.loads(raw) if raw else None


def wait(url, headers=None, seconds=420):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers or {}), timeout=4
            ) as r:
                if 200 <= r.status < 300:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(3)
    raise RuntimeError("Readiness timeout: " + url)


def bucket(name, env):
    # S3 SigV4 PUT bucket. No additional long-running service or host dependency.
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    day = now.strftime("%Y%m%d")
    host = "127.0.0.1:28103"
    payload = hashlib.sha256(b"").hexdigest()
    path = "/" + name
    headers = f"host:{host}\nx-amz-content-sha256:{payload}\nx-amz-date:{stamp}\n"
    signed = "host;x-amz-content-sha256;x-amz-date"
    canonical = f"PUT\n{path}\n\n{headers}\n{signed}\n{payload}"
    scope = f"{day}/us-east-1/s3/aws4_request"
    tosign = (
        "AWS4-HMAC-SHA256\n"
        + stamp
        + "\n"
        + scope
        + "\n"
        + hashlib.sha256(canonical.encode()).hexdigest()
    )
    k = ("AWS4" + env["MINIO_ROOT_PASSWORD"]).encode()
    for part in (day, "us-east-1", "s3", "aws4_request"):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(k, tosign.encode(), hashlib.sha256).hexdigest()
    h = {
        "Host": host,
        "x-amz-content-sha256": payload,
        "x-amz-date": stamp,
        "Authorization": f"AWS4-HMAC-SHA256 Credential=day28minio/{scope}, SignedHeaders={signed}, Signature={sig}",
    }
    try:
        with urllib.request.urlopen(
            urllib.request.Request(
                "http://" + host + path, data=b"", headers=h, method="PUT"
            ),
            timeout=10,
        ):
            pass
    except urllib.error.HTTPError as e:
        if e.code != 409 or b"BucketAlreadyOwnedByYou" not in e.read():
            raise RuntimeError(
                f"Bucket creation failed: {name}, HTTP {e.code}"
            ) from None


def gateway(env, embedding_only=False):
    p = ROOT / ".work/gateway.env"
    saved = read(p)
    auth = {"Authorization": "Bearer " + env["LITELLM_MASTER_KEY"]}
    url = "http://127.0.0.1:28108"
    for var, alias, model, budget in [
        ("AGENT_LLM_KEY", "agent-api", "llm", 1.0),
        ("RESEARCH_LLM_KEY", "research-agent", "llm", 0.5),
        ("PIPELINE_LLM_KEY", "pipeline", "embed", 0.5),
        ("KNOWLEDGE_LLM_KEY", "mcp-knowledge", "embed", 0.5),
    ]:
        if embedding_only and model != "embed":
            continue
        key = saved.get(var)
        if key:
            try:
                req(url + "/v1/models", headers={"Authorization": "Bearer " + key})
                continue
            except urllib.error.HTTPError as e:
                if e.code not in (401, 403):
                    raise
        out = req(
            url + "/key/generate",
            "POST",
            {"key_alias": alias, "models": [model], "max_budget": budget},
            auth,
        )
        saved[var] = out["key"]
        write(p, saved)
    if embedding_only:
        print("Gateway embedding virtual keys ready.")
        return
    # LiteLLM checks MCP grants independently of model access, including
    # for existing keys created before the MCP servers were registered.
    servers = {
        item["server_name"]: item["server_id"]
        for item in req(url + "/v1/mcp/server", headers=auth)
    }
    req(
        url + "/key/update",
        "POST",
        {
            "key": saved["AGENT_LLM_KEY"],
            "object_permission": {
                "mcp_servers": [
                    servers[name] for name in ("data", "knowledge", "actions")
                ]
            },
        },
        auth,
    )
    print("Gateway virtual keys ready.")


def sandbox_image():
    image = "python:3.12.10-slim"
    if subprocess.run(
        ["docker", "image", "inspect", image], capture_output=True
    ).returncode:
        sh("docker", "pull", image)


def airflow_init():
    dc("run", "--rm", "--no-deps", "airflow", "db", "migrate", capture_output=True)
    # Airflow user provisioning is idempotent by checking existing user list.
    r = dc(
        "run",
        "--rm",
        "--no-deps",
        "airflow",
        "users",
        "list",
        "--output",
        "json",
        capture_output=True,
        text=True,
    )
    for line in r.stdout.splitlines():
        if line.strip().startswith("["):
            try:
                users = json.loads(line)
            except ValueError:
                continue
            if isinstance(users, list):
                break
    else:
        raise RuntimeError("Airflow user list not valid JSON")
    if not any(u.get("username") == "admin" for u in users):
        dc(
            "run",
            "--rm",
            "--no-deps",
            "airflow",
            "bash",
            "-c",
            'airflow users create --username admin --firstname Day28 --lastname Admin --role Admin --email admin@day28.local --password "$AIRFLOW_ADMIN_PASSWORD"',
            stdout=subprocess.DEVNULL,
        )


def up(env):
    missing = [p for p in MODULES if not (ROOT / p).is_file()]
    if not any((ROOT / "data/postgres").glob("*.sql")):
        missing.append("data/postgres/*.sql")
    if not any((ROOT / "data/dags").rglob("*.py")):
        missing.append("data/dags/*.py")
    if missing:
        raise RuntimeError("Merge Data/Agent first; missing: " + ", ".join(missing))
    llm = read(ROOT / ".llm.env")
    if not all(llm.get(k) for k in ("LLM_MODEL", "LLM_API_BASE", "LLM_API_KEY")):
        raise RuntimeError(
            "Configure LLM_MODEL, LLM_API_BASE and LLM_API_KEY in .llm.env from .llm.env.example first"
        )
    models()
    sandbox_image()
    core(env)
    dc(
        "up",
        "-d",
        "--wait",
        "--wait-timeout",
        "420",
        "clickhouse",
        "redis",
        "langfuse-web",
        "langfuse-worker",
        "prometheus",
        "grafana",
    )
    dc("up", "-d", "--wait", "--wait-timeout", "600", "vllm-embedding", "litellm")
    gateway(env)
    airflow_init()
    dc("up", "-d", "--wait", "--wait-timeout", "420", "connect")
    dc("run", "--rm", "--no-deps", "register-cdc", capture_output=True)
    dc(
        "up",
        "-d",
        "--build",
        "--wait",
        "--wait-timeout",
        "420",
        "pipeline",
        "airflow",
        "airflow-scheduler",
    )
    dc(
        "up",
        "-d",
        "--build",
        "--wait",
        "--wait-timeout",
        "420",
        "mcp-data",
        "mcp-knowledge",
        "mcp-actions",
        "research-agent",
        "sandbox-runner",
        "agent-api",
    )
    wait_for_publication(env)
    dc("ps")


def wait_for_publication(env):
    # Airflow can be healthy before the initial CDC snapshot and document DAG finish.
    print("Waiting for published Gold and indexed documents...", flush=True)
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        try:
            gold = req(
                "http://127.0.0.1:28116/publication",
                headers={"Authorization": "Bearer " + env["PIPELINE_TOKEN"]},
            )
            docs = req(
                "http://127.0.0.1:28107/collections/docs",
                headers={"api-key": env["QDRANT_API_KEY"]},
            )
            if (
                gold
                and gold.get("gold_version") is not None
                and docs["result"]["points_count"] > 0
            ):
                return
        except urllib.error.HTTPError as exc:
            if exc.code not in (404, 503):
                raise
        except OSError:
            pass
        time.sleep(5)
    raise RuntimeError(
        "No Gold publication or indexed docs after 15 minutes. Check CDC, Airflow and pipeline."
    )


def seed():
    folder = ROOT / ".work/data"
    present = [
        (folder / f).is_file()
        for f in ["accounts.csv", "orders.csv", "credit_requests.csv", "documents.json"]
    ]
    if all(present):
        return
    if any(present):
        raise RuntimeError("Incomplete seed files. Check .work/data before proceeding.")
    sh(sys.executable, "data/generate.py", "--seed", os.environ.get("DATA_SEED", "28"))


def data_up(env):
    seed()
    core(env)
    dc("build", "pipeline")
    dc("up", "-d", "--wait", "--wait-timeout", "240", "connect")
    dc("run", "--rm", "--no-deps", "register-cdc", capture_output=True)
    airflow_init()
    dc(
        "up",
        "-d",
        "--wait",
        "--wait-timeout",
        "300",
        "pipeline",
        "mcp-data",
        "mcp-knowledge",
        "airflow",
        "airflow-scheduler",
        "prometheus",
        "grafana",
    )


def data_verify(env):
    wait(
        "http://127.0.0.1:28116/publication",
        {"Authorization": "Bearer " + env["PIPELINE_TOKEN"]},
        seconds=240,
    )
    for port in (28112, 28113, 28116):
        url = f"http://127.0.0.1:{port}/metrics"
        try:
            req(url)
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise
        else:
            raise RuntimeError("Anonymous metrics access allowed")
        with urllib.request.urlopen(
            urllib.request.Request(
                url, headers={"Authorization": "Bearer " + env["METRICS_TOKEN"]}
            ),
            timeout=10,
        ) as r:
            if r.status != 200:
                raise RuntimeError("Metrics unavailable")
    needed = {"pipeline", "mcp-data", "mcp-knowledge", "prometheus", "qdrant"}
    for _ in range(15):
        targets = req("http://127.0.0.1:28106/api/v1/targets")["data"]["activeTargets"]
        up = {t["labels"]["job"] for t in targets if t["health"] == "up"}
        if needed <= up:
            break
        time.sleep(2)
    else:
        raise RuntimeError("Missing Data scrape targets")
    print("PASS Data publication, authenticated metrics and 5 Prometheus targets")


def core(env):
    if os.environ.get("DAY28_ISOLATED") != "1" and not any(
        (ROOT / "data/postgres").glob("*.sql")
    ):
        raise RuntimeError(
            "Missing data/postgres; merge Data schema before initializing Postgres volume"
        )
    if os.environ.get("DAY28_ISOLATED") != "1":
        seed()
    dc(
        "up",
        "-d",
        "--wait",
        "--wait-timeout",
        "420",
        "postgres",
        "kafka",
        "minio",
        "qdrant",
    )
    for n in ("lake", "artifacts", "langfuse"):
        bucket(n, env)
    wait("http://127.0.0.1:28107/collections", {"api-key": env["QDRANT_API_KEY"]})


def platform_check(env):
    sandbox_image()
    core(env)
    dc(
        "up",
        "-d",
        "--build",
        "--wait",
        "--wait-timeout",
        "300",
        "connect",
        "clickhouse",
        "redis",
        "langfuse-web",
        "langfuse-worker",
        "sandbox-runner",
        "prometheus",
        "grafana",
    )
    dc(
        "exec",
        "-T",
        "prometheus",
        "promtool",
        "check",
        "config",
        "/etc/prometheus/prometheus.yml",
    )
    dc("exec", "-T", "prometheus", "kill", "-HUP", "1")
    sh(sys.executable, "tests/platform/sandbox_smoke.py")
    verify(dc, req, env, isolated=True)


def main():
    a = argparse.ArgumentParser()
    a.add_argument(
        "action",
        choices=[
            "init-env",
            "models",
            "up",
            "core",
            "stop",
            "status",
            "verify",
            "sandbox",
            "platform-check",
            "platform-stop",
            "test-embedding",
            "data-up",
            "data-verify",
            "data-embed",
            "data-check",
            "data-stop",
        ],
    )
    cmd = a.parse_args().action
    if cmd == "models":
        return models()
    if cmd in ("data-check", "data-stop", "data-verify", "data-embed"):
        os.environ["DAY28_DATA_CHECK"] = "1"
    if cmd.startswith("platform-") or cmd == "test-embedding":
        os.environ["DAY28_ISOLATED"] = "1"
    elif os.environ.get("DAY28_ISOLATED") == "1" and cmd in ("up", "core"):
        raise RuntimeError("Use platform-check for isolated services")
    env = init()
    if cmd == "init-env":
        return
    if cmd in ("data-up", "data-check"):
        data_up(env)
        return data_verify(env)
    if cmd == "data-embed":
        models()
        dc(
            "up",
            "-d",
            "--no-deps",
            "--wait",
            "--wait-timeout",
            "600",
            "vllm-embedding",
            "litellm",
        )
        gateway(env, embedding_only=True)
        dc(
            "up",
            "-d",
            "--no-deps",
            "--wait",
            "--wait-timeout",
            "180",
            "pipeline",
            "mcp-knowledge",
        )
        return
    if cmd == "data-verify":
        return data_verify(env)
    if cmd == "data-stop":
        return dc("stop")
    if cmd == "up":
        up(env)
    elif cmd == "core":
        core(env)
    elif cmd in ("stop", "platform-stop"):
        dc("stop")
    elif cmd == "status":
        dc("ps", "-a")
    elif cmd == "verify":
        verify(dc, req, env)
    elif cmd == "test-embedding":
        dc("up", "-d", "--no-deps", "--wait", "--wait-timeout", "600", "vllm-embedding")
        sh(sys.executable, "tests/platform/embedding_smoke.py")
    elif cmd == "platform-check":
        platform_check(env)
    elif cmd == "sandbox":
        sandbox_image()
        dc(
            "up",
            "-d",
            "--no-deps",
            "--build",
            "--wait",
            "--wait-timeout",
            "120",
            "sandbox-runner",
        )


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        # Do not stringify HTTP request/response or subprocess arguments that may expose secrets.
        print(
            "Platform action failed: "
            + (str(e) if type(e) is RuntimeError else type(e).__name__),
            file=sys.stderr,
        )
        sys.exit(1)
