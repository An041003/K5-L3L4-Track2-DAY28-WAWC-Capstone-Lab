import base64
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYS = "DATA_READER_PASSWORD METRICS_TOKEN PG_ADMIN_PASSWORD CDC_PASSWORD INGEST_DB_PASSWORD APP_DB_PASSWORD AIRFLOW_DB_PASSWORD LITELLM_DB_PASSWORD LANGFUSE_DB_PASSWORD AGENT_DB_PASSWORD MINIO_ROOT_PASSWORD QDRANT_API_KEY LITELLM_MASTER_KEY JWT_SECRET PIPELINE_TOKEN SANDBOX_TOKEN A2A_TOKEN ANALYST_PASSWORD VIEWER_PASSWORD AIRFLOW_WEB_SECRET AIRFLOW_ADMIN_PASSWORD CLICKHOUSE_PASSWORD REDIS_PASSWORD LANGFUSE_NEXTAUTH_SECRET LANGFUSE_SALT LANGFUSE_ENCRYPTION_KEY LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY LANGFUSE_ADMIN_PASSWORD GRAFANA_ADMIN_PASSWORD AIRFLOW_FERNET_KEY".split()


def read(path):
    return (
        dict(
            line.split("=", 1)
            for line in path.read_text(encoding="utf-8").splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        )
        if path.exists()
        else {}
    )


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        for k, v in data.items():
            f.write(f"{k}={v}\n")
    os.chmod(path, 0o600)


def init():
    p = ROOT / ".env"
    data = read(p)
    for key in KEYS:
        if not data.get(key):
            data[key] = (
                {
                    "AIRFLOW_FERNET_KEY": lambda: base64.urlsafe_b64encode(
                        secrets.token_bytes(32)
                    ).decode(),
                    "LANGFUSE_PUBLIC_KEY": lambda: "pk-lf-" + secrets.token_hex(16),
                    "LANGFUSE_SECRET_KEY": lambda: "sk-lf-" + secrets.token_hex(24),
                    "LITELLM_MASTER_KEY": lambda: "sk-" + secrets.token_hex(24),
                }.get(key, lambda: secrets.token_hex(32))
            )()
    data.setdefault("SANDBOX_RUNTIME", "runc")
    if data["SANDBOX_RUNTIME"] not in ("runc", "runsc"):
        raise RuntimeError("Invalid SANDBOX_RUNTIME")
    if data != read(p):
        write(p, data)
    # Prometheus supports bearer auth file, Qdrant accepts Authorization: Bearer API key.
    # Generated file outside tracked source; mount separately into Prometheus.
    q = ROOT / ".work/qdrant-token"
    q.parent.mkdir(exist_ok=True)
    if not q.exists() or q.read_text(encoding="utf-8") != data["QDRANT_API_KEY"]:
        with os.fdopen(
            os.open(q, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
            "w",
            encoding="utf8",
        ) as f:
            f.write(data["QDRANT_API_KEY"])
    os.chmod(q, 0o600)
    q = ROOT / ".work/metrics-token"
    with os.fdopen(
        os.open(q, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf8"
    ) as f:
        f.write(data["METRICS_TOKEN"])
    os.chmod(q, 0o600)
    gw = ROOT / ".work/gateway.env"
    if not gw.exists():
        write(gw, {})
    print("Local secrets initialized; no values displayed.")
    return data


if __name__ == "__main__":
    init()
