"""Prepare the isolated Data + Agent stack or register virtual keys after startup."""

import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

work = Path(".work")
data = work / "data.env"
agent = work / "agent.env"
if not agent.exists():
    with agent.open("x") as out:
        for name in [
            "LITELLM_DB_PASSWORD",
            "AGENT_DB_PASSWORD",
            "A2A_TOKEN",
            "SANDBOX_TOKEN",
            "VIEWER_PASSWORD",
            "ANALYST_PASSWORD",
            "LITELLM_MASTER_KEY",
            "AGENT_LLM_KEY",
            "RESEARCH_LLM_KEY",
        ]:
            prefix = "sk-" if name.endswith("_KEY") else ""
            print(name + "=" + prefix + secrets.token_hex(32), file=out)
if "--keys" in sys.argv:
    env = dict(
        line.split("=", 1)
        for f in (data, agent)
        for line in f.read_text().splitlines()
        if "=" in line
    )

    def request(path, body=None):
        req = urllib.request.Request(
            "http://127.0.0.1:28108/" + path,
            json.dumps(body).encode() if body is not None else None,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + env["LITELLM_MASTER_KEY"],
            },
        )
        with urllib.request.urlopen(req, timeout=45) as response:
            return json.load(response)

    for name, model, budget in [
        ("AGENT_LLM_KEY", "llm", 1),
        ("RESEARCH_LLM_KEY", "llm", 0.5),
        ("EMBED_API_KEY", "embed", 0.5),
    ]:
        try:
            request(
                "key/generate",
                {"key": env[name], "models": [model], "max_budget": budget},
            )
        except urllib.error.HTTPError as e:
            if e.code not in (400, 409):
                raise
            info = request("key/info", {"keys": [env[name]]})["info"]
            if not info or info[0]["models"] != [model]:
                raise
        if name == "AGENT_LLM_KEY":
            servers = {
                item["server_name"]: item["server_id"]
                for item in request("v1/mcp/server")
            }
            allowed = [servers[s] for s in ("data", "knowledge", "actions")]
            request(
                "key/update",
                {"key": env[name], "object_permission": {"mcp_servers": allowed}},
            )
        print(name, "ready")


def ensure_langfuse_db(admin_dsn, langfuse_pw, role_name="langfuse", db_name="langfuse"):
    """Idempotently create Langfuse role and DB without altering existing ones."""
    import psycopg
    from psycopg import sql

    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        if not conn.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s", (role_name,)
        ).fetchone():
            conn.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role_name), sql.Literal(langfuse_pw)
                )
            )
        if not conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)
        ).fetchone():
            conn.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(db_name), sql.Identifier(role_name)
                )
            )


if "--obs" in sys.argv or "--obs-db" in sys.argv:
    import jwt

    def read_env(path):
        return (
            dict(
                line.split("=", 1)
                for line in path.read_text(encoding="utf-8").splitlines()
                if "=" in line and not line.lstrip().startswith("#")
            )
            if path.exists()
            else {}
        )

    def write_secret(path, content):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
            out.write(content)
        os.chmod(path, 0o600)

    obs_path = work / "obs.env"
    obs_env = read_env(obs_path)
    for k in (
        "LANGFUSE_DB_PASSWORD",
        "CLICKHOUSE_PASSWORD",
        "REDIS_PASSWORD",
        "LANGFUSE_NEXTAUTH_SECRET",
        "LANGFUSE_SALT",
        "LANGFUSE_ENCRYPTION_KEY",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_ADMIN_PASSWORD",
        "GRAFANA_ADMIN_PASSWORD",
    ):
        if not obs_env.get(k):
            if k == "LANGFUSE_PUBLIC_KEY":
                obs_env[k] = "pk-lf-" + secrets.token_hex(16)
            elif k == "LANGFUSE_SECRET_KEY":
                obs_env[k] = "sk-lf-" + secrets.token_hex(24)
            else:
                obs_env[k] = secrets.token_hex(32)
    write_secret(obs_path, "".join(f"{k}={v}\n" for k, v in obs_env.items()))
    data_env = read_env(data)
    agent_env = read_env(agent)
    write_secret(work / "qdrant-token", data_env["QDRANT_API_KEY"])
    write_secret(work / "litellm-token", agent_env["LITELLM_MASTER_KEY"])
    write_secret(work / "pipeline-token", data_env["PIPELINE_TOKEN"])
    now = int(time.time())
    write_secret(
        work / "mcp-token",
        jwt.encode(
            {
                "iss": "vin-day28",
                "sub": "prometheus",
                "role": "viewer",
                "iat": now,
                "exp": now + 86400,
            },
            data_env["JWT_SECRET"],
            algorithm="HS256",
        ),
    )
    print("Observability secrets and scrape tokens ready (no values displayed).")
    if "--obs-db" in sys.argv:
        ensure_langfuse_db(
            f"postgresql://postgres:{data_env['PG_ADMIN_PASSWORD']}@127.0.0.1:25432/postgres",
            obs_env["LANGFUSE_DB_PASSWORD"],
        )
        print("Langfuse role and database ready.")
