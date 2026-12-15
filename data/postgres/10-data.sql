\set ON_ERROR_STOP on
\getenv cdc_pw CDC_PASSWORD
\getenv ingest_pw INGEST_DB_PASSWORD
\getenv app_pw APP_DB_PASSWORD
\getenv reader_pw DATA_READER_PASSWORD
\getenv airflow_pw AIRFLOW_DB_PASSWORD

CREATE ROLE cdc LOGIN REPLICATION PASSWORD :'cdc_pw';
CREATE ROLE ingest LOGIN PASSWORD :'ingest_pw';
CREATE ROLE agent_app LOGIN PASSWORD :'app_pw';
CREATE ROLE data_reader LOGIN PASSWORD :'reader_pw';
CREATE ROLE airflow LOGIN PASSWORD :'airflow_pw';
CREATE DATABASE airflow OWNER airflow;
\connect capstone
CREATE EXTENSION IF NOT EXISTS vector;
BEGIN;
CREATE SCHEMA crm;
CREATE SCHEMA erp;
CREATE SCHEMA serving;
CREATE TABLE crm.accounts (
    id text PRIMARY KEY CHECK (id ~ '^C-[0-9]+$'),
    display_name text NOT NULL, region text NOT NULL,
    segment text NOT NULL CHECK (segment IN ('sme','mid','enterprise')),
    status text NOT NULL CHECK (status IN ('active','paused','pending')),
    credit_vnd bigint NOT NULL CHECK (credit_vnd >= 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE erp.orders (
    id text PRIMARY KEY CHECK (id ~ '^O-[0-9]+$'),
    account_id text NOT NULL REFERENCES crm.accounts(id) ON DELETE CASCADE,
    amount_vnd bigint NOT NULL CHECK (amount_vnd >= 0),
    status text NOT NULL CHECK (status IN ('draft','confirmed','paid')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE erp.credit_requests (
    id text PRIMARY KEY CHECK (id ~ '^R-[0-9]+$'),
    account_id text NOT NULL REFERENCES crm.accounts(id) ON DELETE CASCADE,
    requested_vnd bigint NOT NULL CHECK (requested_vnd > 0), reason text NOT NULL,
    status text NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted','approved','rejected')),
    idempotency_key text NOT NULL UNIQUE, updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE serving.account_features (
    account_id text PRIMARY KEY, display_name text NOT NULL, region text NOT NULL, credit_vnd bigint NOT NULL,
    confirmed_orders bigint NOT NULL, confirmed_total_vnd bigint NOT NULL, open_requests bigint NOT NULL,
    gold_version bigint NOT NULL
);
\copy crm.accounts FROM '/seed/accounts.csv' CSV HEADER
\copy erp.orders FROM '/seed/orders.csv' CSV HEADER
\copy erp.credit_requests FROM '/seed/credit_requests.csv' CSV HEADER
CREATE PUBLICATION day28_publication FOR TABLE crm.accounts, erp.orders, erp.credit_requests;
GRANT USAGE ON SCHEMA crm, erp TO cdc, agent_app, data_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA crm, erp TO cdc, agent_app, data_reader;
GRANT INSERT ON erp.credit_requests TO agent_app;
GRANT USAGE ON SCHEMA serving TO ingest, agent_app, data_reader;
GRANT SELECT ON serving.account_features TO data_reader, agent_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON serving.account_features TO ingest;
COMMIT;
