"""Single-user lab runner. Docker socket is privileged; do not expose publicly."""

import os
import secrets
import threading
import time
from contextlib import closing
from typing import Annotated

import docker
from docker.errors import DockerException, NotFound
from fastapi import FastAPI, Header, HTTPException
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from pydantic import BaseModel, ConfigDict, StringConstraints
from requests.exceptions import ConnectionError, ReadTimeout, RequestException
from starlette.responses import Response

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
IMAGE = "python:3.12.10-slim"
TOKEN = os.environ.get("SANDBOX_TOKEN", "")
RUNTIME = os.environ.get("SANDBOX_RUNTIME", "runc")
if not TOKEN or RUNTIME not in {"runc", "runsc"}:
    raise RuntimeError("Sandbox token/runtime not configured")
SLOTS = threading.BoundedSemaphore(int(os.environ.get("SANDBOX_CONCURRENCY", "2")))
RUNS = Counter("day28_sandbox_runs_total", "Sandbox runs", ["outcome"])
for outcome in ("ok", "error", "timeout"):
    RUNS.labels(outcome)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, StringConstraints(min_length=1, max_length=8000)]


def authorize(header):
    if not header or not secrets.compare_digest(
        header.encode(), ("Bearer " + TOKEN).encode()
    ):
        raise HTTPException(401, "Unauthorized")


def client():
    return docker.from_env(timeout=15)


@app.get("/health")
def health():
    try:
        with closing(client()) as d:
            d.ping()
            d.images.get(IMAGE)
            if RUNTIME not in d.info().get("Runtimes", {}):
                raise RuntimeError("Runtime missing")
    except (DockerException, RuntimeError):
        raise HTTPException(503, "Docker/image/runtime not ready") from None
    return {"status": "ok"}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/probe")
def probe(authorization: str | None = Header(default=None)):
    authorize(authorization)
    try:
        with closing(client()) as d:
            info = d.info()
            if RUNTIME not in info.get("Runtimes", {}):
                raise HTTPException(503, "Runtime not available")
            return {"kernel": info.get("KernelVersion", "unknown"), "runtime": RUNTIME}
    except (DockerException, RequestException):
        raise HTTPException(503, "Docker unavailable") from None


@app.post("/run")
def run(body: RunRequest, authorization: str | None = Header(default=None)):
    authorize(authorization)
    if "\x00" in body.code:
        raise HTTPException(422, "NUL in code")
    if not SLOTS.acquire(blocking=False):
        raise HTTPException(429, "Sandbox busy")
    start = time.monotonic()
    c = None
    d = None
    outcome = "error"
    try:
        d = client()
        # No caller-controlled image, runtime, mounts, network or Docker options.
        d.images.get(IMAGE)
        c = d.containers.create(
            IMAGE,
            command=["python", "-I", "-B", "-c", body.code],
            network_mode="none",
            read_only=True,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            pids_limit=32,
            mem_limit="128m",
            memswap_limit="128m",
            nano_cpus=500_000_000,
            user="65534:65534",
            tmpfs={"/tmp": "rw,noexec,nosuid,nodev,size=16m,mode=1777"},
            runtime=RUNTIME,
            init=True,
            stdin_open=False,
            tty=False,
            log_config={
                "type": "json-file",
                "config": {"max-size": "64k", "max-file": "1"},
            },
            labels={"vin-day28.sandbox": "true"},
        )
        c.start()
        timed_out = False
        try:
            status = c.wait(timeout=10)
            exit_code = int(status["StatusCode"])
        except (ReadTimeout, ConnectionError) as exc:
            if isinstance(exc, ConnectionError) and "timed out" not in str(exc).lower():
                raise
            timed_out = True
            try:
                c.kill()
            except NotFound:
                pass
            exit_code = int(c.wait(timeout=5)["StatusCode"])
        c.reload()
        out = c.logs(stdout=True, stderr=False).decode("utf-8", errors="replace")[
            -4000:
        ]
        err = c.logs(stdout=False, stderr=True).decode("utf-8", errors="replace")[
            -2000:
        ]
        oom = bool(c.attrs.get("State", {}).get("OOMKilled", False))
        actual = c.attrs["HostConfig"]["Runtime"]
        if actual != RUNTIME:
            raise HTTPException(503, "Unexpected sandbox runtime")
        outcome = (
            "timeout"
            if timed_out
            else ("ok" if exit_code == 0 and not oom else "error")
        )
        return {
            "exit_code": exit_code,
            "timed_out": timed_out,
            "stdout": out,
            "stderr": err,
            "oom_killed": oom,
            "runtime": actual,
            "seconds": round(time.monotonic() - start, 3),
        }
    except (DockerException, RequestException):
        raise HTTPException(503, "Sandbox infrastructure failure") from None
    finally:
        try:
            if c is not None:
                try:
                    c.remove(force=True, v=True)
                except NotFound:
                    pass
        finally:
            SLOTS.release()
            RUNS.labels(outcome).inc()
            if d is not None:
                d.close()
