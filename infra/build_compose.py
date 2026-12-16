from pathlib import Path

import yaml

S = {}


def add(
    n,
    image=None,
    build=None,
    profile="core",
    mem="512m",
    nets=("core-net",),
    ports=(),
    env=None,
    volumes=(),
    health=None,
    depends=None,
    **kw,
):
    d = {"profiles": [profile], "mem_limit": mem, "networks": list(nets)}
    if image:
        d["image"] = image
    if build:
        d["build"] = build
    if ports:
        d["ports"] = [f"127.0.0.1:{h}:{c}" for h, c in ports]
    if env:
        d["environment"] = env
    if volumes:
        d["volumes"] = list(volumes)
    if health:
        d["healthcheck"] = {
            "test": health,
            "interval": "10s",
            "timeout": "5s",
            "retries": 30,
            "start_period": "30s",
        }
    if depends:
        d["depends_on"] = {x: {"condition": y} for x, y in depends.items()}
    d.update(kw)
    S[n] = d


def E(n):
    return "${" + n + ":-}"


def DB(role, secret, db):
    return "postgresql://" + role + ":" + E(secret) + "@postgres:5432/" + db


def http(port, path="/health"):
    return [
        "CMD",
        "python",
        "-c",
        f'import urllib.request; urllib.request.urlopen("http://127.0.0.1:{port}{path}",timeout=3)',
    ]


pg_env = {
    k: E(k)
    for k in [
        "CDC_PASSWORD",
        "INGEST_DB_PASSWORD",
        "APP_DB_PASSWORD",
        "AIRFLOW_DB_PASSWORD",
        "LITELLM_DB_PASSWORD",
        "LANGFUSE_DB_PASSWORD",
        "AGENT_DB_PASSWORD",
    ]
}
add(
    "postgres",
    "pgvector/pgvector:pg16",
    mem="1g",
    nets=("core-net", "agents-net", "obs-net"),
    env={
        "POSTGRES_USER": "postgres",
        "POSTGRES_PASSWORD": E("PG_ADMIN_PASSWORD"),
        **pg_env,
    },
    volumes=[
        "pg-data:/var/lib/postgresql/data",
        "./infra/postgres-init.sh:/docker-entrypoint-initdb.d/00-platform.sh:ro",
        "./data/postgres:/opt/day28-data:ro",
    ],
    health=["CMD-SHELL", "pg_isready -h 127.0.0.1 -U postgres -d capstone"],
    command=[
        "postgres",
        "-c",
        "wal_level=logical",
        "-c",
        "max_replication_slots=8",
        "-c",
        "max_wal_senders=8",
    ],
)
add(
    "kafka",
    "apache/kafka:3.9.1",
    mem="1200m",
    env={
        "KAFKA_NODE_ID": "1",
        "KAFKA_PROCESS_ROLES": "broker,controller",
        "KAFKA_LISTENERS": "PLAINTEXT://:9092,CONTROLLER://:9093",
        "KAFKA_ADVERTISED_LISTENERS": "PLAINTEXT://kafka:9092",
        "KAFKA_CONTROLLER_LISTENER_NAMES": "CONTROLLER",
        "KAFKA_LISTENER_SECURITY_PROTOCOL_MAP": "CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT",
        "KAFKA_CONTROLLER_QUORUM_VOTERS": "1@kafka:9093",
        "KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR": "1",
        "KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR": "1",
        "KAFKA_TRANSACTION_STATE_LOG_MIN_ISR": "1",
        "KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS": "0",
        "KAFKA_HEAP_OPTS": "-Xms256m -Xmx768m",
        "KAFKA_LOG_DIRS": "/var/lib/kafka/data",
        "CLUSTER_ID": "MkU3OEVBNTcwNTJENDM2Qk",
    },
    volumes=["kafka-data:/var/lib/kafka/data"],
    health=[
        "CMD-SHELL",
        "/opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list >/dev/null",
    ],
)
add(
    "minio",
    "bitnamilegacy/minio:2025.7.23-debian-12-r3",
    mem="800m",
    nets=("core-net", "obs-net"),
    ports=[(28103, 9000), (28104, 9001)],
    env={
        "MINIO_ROOT_USER": "day28minio",
        "MINIO_ROOT_PASSWORD": E("MINIO_ROOT_PASSWORD"),
    },
    volumes=["minio-data:/bitnami/minio/data"],
    entrypoint=["minio"],
    command=["server", "/bitnami/minio/data", "--console-address", ":9001"],
    health=["CMD-SHELL", "curl -fsS http://localhost:9000/minio/health/live"],
)
add(
    "qdrant",
    "qdrant/qdrant:v1.20.3",
    mem="1g",
    nets=("core-net", "agents-net", "obs-net"),
    ports=[(28107, 6333)],
    env={"QDRANT__SERVICE__API_KEY": E("QDRANT_API_KEY")},
    volumes=["qdrant-data:/qdrant/storage"],
)
add(
    "vllm-embedding",
    "vllm/vllm-openai-cpu:v0.35.0",
    profile="agents",
    mem="5g",
    shm_size="512m",
    nets=("models",),
    env={
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "VLLM_CPU_KVCACHE_SPACE": "1",
        # MiniLM's SentenceTransformer default is 128. Check the BERT position table in embedding.py.
        "VLLM_ALLOW_LONG_MAX_MODEL_LEN": "1",
        "VLLM_NO_USAGE_STATS": "1",
        "VLLM_CPU_OMP_THREADS_BIND": "nobind",
        "OMP_NUM_THREADS": "4",
    },
    volumes=["./models/embedding:/model:ro"],
    health=http(8000),
    command=[
        "/model",
        "--enforce-eager",
        "--runner",
        "pooling",
        "--served-model-name",
        "embed",
        "--max-model-len",
        "512",
        "--host",
        "0.0.0.0",
    ],
)
add(
    "connect",
    "quay.io/debezium/connect:3.2.0.Final",
    profile="data",
    mem="1300m",
    ports=[(28115, 8083)],
    env={
        "BOOTSTRAP_SERVERS": "kafka:9092",
        "GROUP_ID": "day28-connect",
        "CONFIG_STORAGE_TOPIC": "day28-connect-config",
        "OFFSET_STORAGE_TOPIC": "day28-connect-offset",
        "STATUS_STORAGE_TOPIC": "day28-connect-status",
        "CONFIG_STORAGE_REPLICATION_FACTOR": "1",
        "OFFSET_STORAGE_REPLICATION_FACTOR": "1",
        "STATUS_STORAGE_REPLICATION_FACTOR": "1",
        "KAFKA_HEAP_OPTS": "-Xms256m -Xmx768m",
    },
    health=["CMD-SHELL", "curl -fsS http://localhost:8083/connectors"],
    depends={"kafka": "service_healthy", "postgres": "service_healthy"},
)
add(
    "register-cdc",
    "quay.io/debezium/connect:3.2.0.Final",
    profile="data",
    mem="256m",
    env={"CDC_PASSWORD": E("CDC_PASSWORD"), "CONNECT_URL": "http://connect:8083"},
    volumes=["./data/cdc:/cdc:ro"],
    entrypoint=["/bin/bash", "/cdc/register.sh"],
    depends={"connect": "service_healthy"},
    restart="no",
)
af = {
    "AIRFLOW__CORE__EXECUTOR": "LocalExecutor",
    "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN": DB(
        "airflow", "AIRFLOW_DB_PASSWORD", "airflow"
    ),
    "AIRFLOW__CORE__LOAD_EXAMPLES": "false",
    "AIRFLOW__CORE__FERNET_KEY": E("AIRFLOW_FERNET_KEY"),
    "AIRFLOW__WEBSERVER__SECRET_KEY": E("AIRFLOW_WEB_SECRET"),
    "AIRFLOW__CORE__PARALLELISM": "4",
    "AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION": "false",
    "PIPELINE_URL": "http://pipeline:8000",
    "PIPELINE_TOKEN": E("PIPELINE_TOKEN"),
    "AIRFLOW_ADMIN_PASSWORD": E("AIRFLOW_ADMIN_PASSWORD"),
}
for n, cmd, ports, h in [
    ("airflow", "webserver", [(28102, 8080)], http(8080)),
    (
        "airflow-scheduler",
        "scheduler",
        [],
        [
            "CMD-SHELL",
            'airflow jobs check --job-type SchedulerJob --hostname "$${HOSTNAME}"',
        ],
    ),
]:
    add(
        n,
        "apache/airflow:2.11.1-python3.11",
        profile="data",
        mem="1800m",
        env=af,
        volumes=["./data/dags:/opt/airflow/dags:ro", "airflow-logs:/opt/airflow/logs"],
        ports=ports,
        health=h,
        depends={"postgres": "service_healthy"},
        command=cmd,
    )
common = {
    "JWT_SECRET": E("JWT_SECRET"),
    "JWT_ISSUER": "vin-day28",
    "LITELLM_URL": "http://litellm:4000",
    "LITELLM_BASE_URL": "http://litellm:4000/v1",
    "PIPELINE_URL": "http://pipeline:8000",
    "PIPELINE_TOKEN": E("PIPELINE_TOKEN"),
    "QDRANT_URL": "http://qdrant:6333",
    "QDRANT_API_KEY": E("QDRANT_API_KEY"),
    "SANDBOX_URL": "http://sandbox-runner:8000",
    "SANDBOX_TOKEN": E("SANDBOX_TOKEN"),
    "A2A_URL": "http://research-agent:8000",
    "A2A_TOKEN": E("A2A_TOKEN"),
    "LANGFUSE_HOST": "http://langfuse-web:3000",
    "LANGFUSE_PUBLIC_KEY": E("LANGFUSE_PUBLIC_KEY"),
    "LANGFUSE_SECRET_KEY": E("LANGFUSE_SECRET_KEY"),
}
add(
    "pipeline",
    build="./data/pipeline",
    profile="data",
    mem="2g",
    nets=("core-net", "agents-net", "obs-net"),
    ports=[(28116, 8000)],
    env={
        "DATABASE_URL": DB("ingest", "INGEST_DB_PASSWORD", "capstone"),
        "KAFKA_BOOTSTRAP_SERVERS": "kafka:9092",
        "AWS_ENDPOINT_URL": "http://minio:9000",
        "AWS_ACCESS_KEY_ID": "day28minio",
        "AWS_SECRET_ACCESS_KEY": E("MINIO_ROOT_PASSWORD"),
        "AWS_REGION": "us-east-1",
        "AWS_ALLOW_HTTP": "true",
        "LITELLM_API_KEY": E("PIPELINE_LLM_KEY"),
        **{
            k: common[k]
            for k in [
                "LITELLM_URL",
                "LITELLM_BASE_URL",
                "PIPELINE_TOKEN",
                "QDRANT_URL",
                "QDRANT_API_KEY",
            ]
        },
    },
    health=http(8000),
    depends={
        "postgres": "service_healthy",
        "kafka": "service_healthy",
        "minio": "service_healthy",
    },
)
add(
    "litellm",
    "ghcr.io/berriai/litellm:v1.111.0",
    profile="agents",
    mem="2g",
    nets=("agents-net", "models", "obs-net"),
    ports=[(28108, 4000)],
    env={
        "DATABASE_URL": DB("litellm", "LITELLM_DB_PASSWORD", "litellm"),
        "LITELLM_MASTER_KEY": E("LITELLM_MASTER_KEY"),
        **{
            k: common[k]
            for k in ["LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"]
        },
    },
    env_file=[{"path": ".llm.env", "required": False}],
    volumes=["./services/litellm/config.yaml:/app/config.yaml:ro"],
    command=["--config", "/app/config.yaml", "--port", "4000"],
    health=http(4000, "/health/liveliness"),
    depends={"postgres": "service_healthy", "vllm-embedding": "service_healthy"},
)
for n, h in [
    ("mcp-data", 28112),
    ("mcp-knowledge", 28113),
    ("mcp-actions", 28114),
    ("research-agent", 28111),
    ("agent-api", 28101),
]:
    env = {"JWT_SECRET": common["JWT_SECRET"], "JWT_ISSUER": common["JWT_ISSUER"]}
    if n == "mcp-data":
        env.update(
            DATABASE_URL=DB("agent_app", "APP_DB_PASSWORD", "capstone"),
            PIPELINE_URL=common["PIPELINE_URL"],
            PIPELINE_TOKEN=common["PIPELINE_TOKEN"],
        )
    if n == "mcp-actions":
        env.update(DATABASE_URL=DB("agent_app", "APP_DB_PASSWORD", "capstone"))
    if n == "mcp-knowledge":
        env.update(
            {
                k: common[k]
                for k in [
                    "LITELLM_URL",
                    "LITELLM_BASE_URL",
                    "QDRANT_URL",
                    "QDRANT_API_KEY",
                ]
            },
            LITELLM_API_KEY=E("KNOWLEDGE_LLM_KEY"),
        )
    if n == "research-agent":
        env.update(
            {
                k: common[k]
                for k in [
                    "LITELLM_URL",
                    "LITELLM_BASE_URL",
                    "A2A_TOKEN",
                    "LANGFUSE_HOST",
                    "LANGFUSE_PUBLIC_KEY",
                    "LANGFUSE_SECRET_KEY",
                ]
            },
            LITELLM_API_KEY=E("RESEARCH_LLM_KEY"),
            MCP_KNOWLEDGE_URL="http://mcp-knowledge:8000/mcp",
        )
    if n == "agent-api":
        env.update(
            {
                k: common[k]
                for k in [
                    "LITELLM_URL",
                    "LITELLM_BASE_URL",
                    "SANDBOX_URL",
                    "SANDBOX_TOKEN",
                    "A2A_URL",
                    "A2A_TOKEN",
                    "LANGFUSE_HOST",
                    "LANGFUSE_PUBLIC_KEY",
                    "LANGFUSE_SECRET_KEY",
                ]
            },
            DATABASE_URL=DB("agent_state", "AGENT_DB_PASSWORD", "agent"),
            LITELLM_API_KEY=E("AGENT_LLM_KEY"),
            MCP_URL="http://litellm:4000/mcp",
            ANALYST_PASSWORD=E("ANALYST_PASSWORD"),
            VIEWER_PASSWORD=E("VIEWER_PASSWORD"),
        )
    add(
        n,
        build="./services/" + n,
        profile="agents",
        mem="512m" if n == "agent-api" else "384m",
        nets=("agents-net", "obs-net") + (("sandbox-net",) if n == "agent-api" else ()),
        ports=[(h, 8000)],
        env=env,
        health=http(8000),
    )
add(
    "sandbox-runner",
    build="./services/sandbox-runner",
    profile="agents",
    mem="384m",
    nets=("sandbox-net",),
    read_only=True,
    cap_drop=["ALL"],
    security_opt=["no-new-privileges:true"],
    env={
        "SANDBOX_TOKEN": E("SANDBOX_TOKEN"),
        "SANDBOX_RUNTIME": "${SANDBOX_RUNTIME:-runc}",
        "SANDBOX_CONCURRENCY": "2",
    },
    volumes=["/var/run/docker.sock:/var/run/docker.sock"],
    health=http(8000),
)
add(
    "clickhouse",
    "clickhouse/clickhouse-server:25.8.33.6-alpine",
    profile="observability",
    mem="1500m",
    nets=("obs-net",),
    env={
        "CLICKHOUSE_DB": "default",
        "CLICKHOUSE_USER": "langfuse",
        "CLICKHOUSE_PASSWORD": E("CLICKHOUSE_PASSWORD"),
        "CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT": "1",
    },
    volumes=["clickhouse-data:/var/lib/clickhouse"],
    health=[
        "CMD-SHELL",
        'clickhouse-client --user langfuse --password "$${CLICKHOUSE_PASSWORD}" --query "SELECT 1" >/dev/null',
    ],
)
add(
    "redis",
    "redis:7.2.11-alpine",
    profile="observability",
    mem="256m",
    nets=("obs-net",),
    env={"REDIS_PASSWORD": E("REDIS_PASSWORD")},
    command=["sh", "-c", 'exec redis-server --requirepass "$$REDIS_PASSWORD"'],
    volumes=["redis-data:/data"],
    health=["CMD-SHELL", 'REDISCLI_AUTH="$$REDIS_PASSWORD" redis-cli ping | grep PONG'],
)
lf = {
    "DATABASE_URL": DB("langfuse", "LANGFUSE_DB_PASSWORD", "langfuse"),
    "NEXTAUTH_URL": "http://127.0.0.1:28109",
    "NEXTAUTH_SECRET": E("LANGFUSE_NEXTAUTH_SECRET"),
    "SALT": E("LANGFUSE_SALT"),
    "ENCRYPTION_KEY": E("LANGFUSE_ENCRYPTION_KEY"),
    "CLICKHOUSE_MIGRATION_URL": "clickhouse://clickhouse:9000",
    "CLICKHOUSE_URL": "http://clickhouse:8123",
    "CLICKHOUSE_USER": "langfuse",
    "CLICKHOUSE_PASSWORD": E("CLICKHOUSE_PASSWORD"),
    "CLICKHOUSE_CLUSTER_ENABLED": "false",
    "REDIS_HOST": "redis",
    "REDIS_PORT": "6379",
    "REDIS_AUTH": E("REDIS_PASSWORD"),
    "LANGFUSE_S3_EVENT_UPLOAD_BUCKET": "langfuse",
    "LANGFUSE_S3_EVENT_UPLOAD_REGION": "us-east-1",
    "LANGFUSE_S3_EVENT_UPLOAD_ACCESS_KEY_ID": "day28minio",
    "LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY": E("MINIO_ROOT_PASSWORD"),
    "LANGFUSE_S3_EVENT_UPLOAD_ENDPOINT": "http://minio:9000",
    "LANGFUSE_S3_EVENT_UPLOAD_FORCE_PATH_STYLE": "true",
    "LANGFUSE_S3_EVENT_UPLOAD_PREFIX": "events/",
    "LANGFUSE_S3_MEDIA_UPLOAD_BUCKET": "langfuse",
    "LANGFUSE_S3_MEDIA_UPLOAD_REGION": "us-east-1",
    "LANGFUSE_S3_MEDIA_UPLOAD_ACCESS_KEY_ID": "day28minio",
    "LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY": E("MINIO_ROOT_PASSWORD"),
    "LANGFUSE_S3_MEDIA_UPLOAD_ENDPOINT": "http://127.0.0.1:28103",
    "LANGFUSE_S3_MEDIA_UPLOAD_FORCE_PATH_STYLE": "true",
    "LANGFUSE_S3_MEDIA_UPLOAD_PREFIX": "media/",
    "TELEMETRY_ENABLED": "false",
    "LANGFUSE_ENABLE_EXPERIMENTAL_FEATURES": "false",
}
lfinit = {
    "LANGFUSE_INIT_ORG_ID": "day28",
    "LANGFUSE_INIT_ORG_NAME": "Day28",
    "LANGFUSE_INIT_PROJECT_ID": "day28-project",
    "LANGFUSE_INIT_PROJECT_NAME": "Capstone",
    "LANGFUSE_INIT_PROJECT_PUBLIC_KEY": E("LANGFUSE_PUBLIC_KEY"),
    "LANGFUSE_INIT_PROJECT_SECRET_KEY": E("LANGFUSE_SECRET_KEY"),
    "LANGFUSE_INIT_USER_EMAIL": "admin@day28.local",
    "LANGFUSE_INIT_USER_NAME": "Day28 Admin",
    "LANGFUSE_INIT_USER_PASSWORD": E("LANGFUSE_ADMIN_PASSWORD"),
}
for n, img, ports, env, h in [
    (
        "langfuse-web",
        "langfuse/langfuse:3.227.1",
        [(28109, 3000)],
        {**lf, **lfinit},
        [
            "CMD",
            "node",
            "-e",
            "fetch('http://langfuse-web:3000/api/public/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))",
        ],
    ),
    (
        "langfuse-worker",
        "langfuse/langfuse-worker:3.227.1",
        [],
        lf,
        [
            "CMD",
            "node",
            "-e",
            "fetch('http://langfuse-worker:3030/api/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))",
        ],
    ),
]:
    add(
        n,
        img,
        profile="observability",
        mem="2g" if n.endswith("web") else "1500m",
        nets=("obs-net",),
        ports=ports,
        env=env,
        health=h,
        depends={
            "postgres": "service_healthy",
            "clickhouse": "service_healthy",
            "redis": "service_healthy",
            "minio": "service_healthy",
        },
    )
add(
    "prometheus",
    "prom/prometheus:v3.5.0",
    profile="observability",
    mem="512m",
    nets=("obs-net", "sandbox-net"),
    ports=[(28106, 9090)],
    volumes=[
        "./observability/prometheus:/etc/prometheus:ro",
        "./.work/qdrant-token:/run/secrets/qdrant-token:ro",
        "prom-data:/prometheus",
    ],
    health=["CMD-SHELL", "wget -q --spider http://localhost:9090/-/ready"],
    user="0:0",
    command=[
        "--config.file=/etc/prometheus/prometheus.yml",
        "--storage.tsdb.path=/prometheus",
        "--storage.tsdb.retention.time=7d",
    ],
)
add(
    "grafana",
    "grafana/grafana:12.1.1",
    profile="observability",
    mem="512m",
    nets=("obs-net",),
    ports=[(28105, 3000)],
    env={
        "GF_SECURITY_ADMIN_USER": "admin",
        "GF_SECURITY_ADMIN_PASSWORD": E("GRAFANA_ADMIN_PASSWORD"),
        "GF_USERS_ALLOW_SIGN_UP": "false",
    },
    volumes=[
        "grafana-data:/var/lib/grafana",
        "./observability/grafana/provisioning:/etc/grafana/provisioning:ro",
        "./observability/grafana/dashboards:/var/lib/grafana/dashboards:ro",
    ],
    health=["CMD-SHELL", "wget -q --spider http://localhost:3000/api/health"],
)
# Qdrant health is checked externally; use auth on Prometheus Qdrant target via generated secret file.
for n in S:
    if n != "register-cdc":
        S[n]["restart"] = "unless-stopped"
# A profile must resolve its dependencies even when enabled alone.
S["postgres"]["profiles"] += ["data", "agents", "observability"]
S["minio"]["profiles"] += ["data", "observability"]
S["kafka"]["profiles"].append("data")
S["postgres"]["volumes"][-1] = {
    "type": "bind",
    "source": "./data/postgres",
    "target": "/opt/day28-data",
    "read_only": True,
    "bind": {"create_host_path": False},
}
S["vllm-embedding"]["healthcheck"]["start_period"] = "300s"
S["airflow-scheduler"]["healthcheck"]["timeout"] = "20s"
S["kafka"]["healthcheck"]["timeout"] = "15s"
S["agent-api"]["depends_on"] = {
    x: {"condition": "service_healthy"}
    for x in [
        "sandbox-runner",
        "mcp-data",
        "mcp-knowledge",
        "mcp-actions",
        "research-agent",
        "litellm",
    ]
}
S["langfuse-worker"]["depends_on"]["langfuse-web"] = {"condition": "service_healthy"}


# Bind the Data module's actual image, paths and environment to the shared stack.
S["postgres"]["environment"]["DATA_READER_PASSWORD"] = E("DATA_READER_PASSWORD")
S["postgres"]["volumes"].insert(-1, "./.work/data:/seed:ro")
S["connect"]["environment"].update(
    CONNECT_CONFIG_PROVIDERS="env",
    CONNECT_CONFIG_PROVIDERS_ENV_CLASS="org.apache.kafka.common.config.provider.EnvVarConfigProvider",
    CONNECT_CONFIG_PROVIDERS_ENV_PARAM_ALLOWLIST_PATTERN="CDC_PASSWORD",
    CDC_PASSWORD=E("CDC_PASSWORD"),
)
S["kafka"]["environment"]["KAFKA_NUM_PARTITIONS"] = "1"
S["register-cdc"].update(
    entrypoint=[
        "curl",
        "-fsS",
        "-o",
        "/dev/null",
        "-X",
        "PUT",
        "-H",
        "Content-Type: application/json",
        "--data-binary",
        "@/config.json",
        "http://connect:8083/connectors/day28/config",
    ],
    volumes=["./data/connector.json:/config.json:ro"],
)
for n in ("pipeline", "mcp-data", "mcp-knowledge"):
    S[n].update(build="./data", image="vin-day28-data:local", pull_policy="never")
    S[n]["environment"]["METRICS_TOKEN"] = E("METRICS_TOKEN")
S["pipeline"]["environment"].update(
    PGHOST="postgres",
    INGEST_DB_PASSWORD=E("INGEST_DB_PASSWORD"),
    KAFKA_BOOTSTRAP="kafka:9092",
    S3_ENDPOINT="http://minio:9000",
    MINIO_ROOT_USER="day28minio",
    MINIO_ROOT_PASSWORD=E("MINIO_ROOT_PASSWORD"),
    DOCUMENTS_FILE="/seed/documents.json",
    EMBED_API_KEY=E("PIPELINE_LLM_KEY"),
)
S["pipeline"]["volumes"] = ["./.work/data:/seed:ro"]
S["mcp-data"]["environment"].pop("DATABASE_URL")
S["mcp-data"]["environment"].update(
    PGHOST="postgres", DATA_READER_PASSWORD=E("DATA_READER_PASSWORD")
)
S["mcp-knowledge"]["environment"]["EMBED_API_KEY"] = E("KNOWLEDGE_LLM_KEY")
for n, kind in [("mcp-data", "data"), ("mcp-knowledge", "knowledge")]:
    S[n]["command"] = ["python", "mcp_read.py", kind]
S["airflow"]["environment"].update(
    AIRFLOW__WEBSERVER__WORKERS="1", AIRFLOW__CORE__PARALLELISM="2"
)
S["airflow-scheduler"]["environment"].update(AIRFLOW__SCHEDULER__PARSING_PROCESSES="1")
S["prometheus"]["volumes"].append("./.work/metrics-token:/run/secrets/metrics-token:ro")


S["langfuse-web"]["environment"]["HOSTNAME"] = "0.0.0.0"
S["langfuse-worker"]["environment"]["HOSTNAME"] = "0.0.0.0"

names = [
    "pg-data",
    "kafka-data",
    "minio-data",
    "qdrant-data",
    "airflow-logs",
    "clickhouse-data",
    "redis-data",
    "prom-data",
    "grafana-data",
]
root = {
    "name": "vin-day28",
    "services": S,
    "networks": {
        n: ({"internal": True} if n in ["models", "sandbox-net"] else {})
        for n in ["core-net", "agents-net", "obs-net", "sandbox-net", "models"]
    },
    "volumes": {n: {} for n in names},
}
if __name__ == "__main__":
    Path(__file__).resolve().parents[1].joinpath("compose.yaml").write_text(
        yaml.safe_dump(root, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
