import os
from datetime import timedelta

import pendulum
import requests
from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.operators.python import PythonOperator, ShortCircuitOperator


def invoke(step, **context):
    response = requests.post(os.getenv("PIPELINE_URL","http://pipeline:8000")+"/steps/"+step,
                             headers={"Authorization": "Bearer "+os.environ["PIPELINE_TOKEN"]},
                             json={"airflow_run_id": context["run_id"]}, timeout=(5, 300))
    if response.status_code == 422:
        raise AirflowFailException(response.text[:1500])
    response.raise_for_status()
    return response.json()["changed"]


def build(dag_id, schedule, steps):
    with DAG(dag_id, schedule=schedule, start_date=pendulum.datetime(2025, 1, 1, tz="UTC"),
             catchup=False, max_active_runs=1, default_args={"retries": 2, "retry_delay": timedelta(seconds=15)}) as dag:
        previous = None
        for name, step in steps:
            operator = ShortCircuitOperator if previous is None else PythonOperator
            task = operator(task_id=name, python_callable=invoke, op_kwargs={"step": step})
            if previous is not None:
                previous >> task
            previous = task
    return dag


cdc_lakehouse = build("cdc_lakehouse", "* * * * *", [("cdc_to_bronze", "bronze"), ("bronze_to_silver", "silver"),
                       ("contract_check", "contract"), ("silver_to_gold", "gold"), ("publish", "publish")])
policy_index = build("policy_index", "*/10 * * * *", [(s, s) for s in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed")])
