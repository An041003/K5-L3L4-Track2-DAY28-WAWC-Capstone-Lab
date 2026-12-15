#!/usr/bin/env bash
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<'SQL'
\getenv cdc CDC_PASSWORD
\getenv ingest INGEST_DB_PASSWORD
\getenv app APP_DB_PASSWORD
\getenv airflow AIRFLOW_DB_PASSWORD
\getenv litellm LITELLM_DB_PASSWORD
\getenv langfuse LANGFUSE_DB_PASSWORD
\getenv agent AGENT_DB_PASSWORD
CREATE ROLE litellm LOGIN PASSWORD :'litellm';
CREATE ROLE langfuse LOGIN PASSWORD :'langfuse';
CREATE ROLE agent_state LOGIN PASSWORD :'agent';
CREATE DATABASE capstone;
CREATE DATABASE litellm OWNER litellm;
CREATE DATABASE langfuse OWNER langfuse;
CREATE DATABASE agent OWNER agent_state;
\connect capstone
CREATE EXTENSION IF NOT EXISTS vector;
SQL
# Data owner provides schema, grants, publication and seed. Never execute unknown file types.
shopt -s nullglob
for f in /opt/day28-data/*.sql; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname capstone -f "$f"
done
if [[ "${PLATFORM_EMPTY_DB:-0}" == "1" ]]; then
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<'SQL'
\getenv airflow AIRFLOW_DB_PASSWORD
CREATE ROLE airflow LOGIN PASSWORD :'airflow';
CREATE DATABASE airflow OWNER airflow;
SQL
fi
shopt -u nullglob
