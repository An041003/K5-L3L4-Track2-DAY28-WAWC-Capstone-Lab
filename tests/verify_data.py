"""Live CDC regression on the lab stack. Creates and removes its own fixture customer."""
import argparse
import json
import os
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class Stack:
    def __init__(self, env_file, integrated=False):
        self.compose = ["docker", "compose", "--env-file", str(env_file), "-f", "compose.data.yaml"]
        if integrated:
            import sys
            sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'infra'))
            from orchestrate import dc
            self.dc=dc
        env = dict(line.split("=", 1) for line in env_file.read_text().splitlines() if "=" in line and not line.startswith("#"))
        self.token = os.getenv("PIPELINE_TOKEN", env["PIPELINE_TOKEN"])
        self.run_id = "verify-"+uuid.uuid4().hex

    def sql(self, query):
        if hasattr(self,'dc'):
            return self.dc('exec','-T','postgres','psql','-XAtq','-v','ON_ERROR_STOP=1',
                           '-U','postgres','-d','capstone',input=query,text=True,capture_output=True).stdout.strip()
        return subprocess.run([*self.compose, "exec", "-T", "postgres", "psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
                               "-U", "postgres", "-d", "capstone"], input=query, text=True,
                              capture_output=True, check=True).stdout.strip()

    def api(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = Request("http://127.0.0.1:28116"+path, data=data, headers={
            "Authorization": "Bearer "+self.token, "Content-Type": "application/json"})
        with urlopen(req, timeout=120) as r:
            return json.load(r)

    def step(self, name):
        return self.api("/steps/"+name, {"airflow_run_id": self.run_id})

    def update(self, ready, timeout=180):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.step("bronze")["changed"]:
                for name in ("silver", "contract", "gold", "publish"):
                    self.step(name)
            if ready():
                return
            time.sleep(1)
        raise TimeoutError("Expected publication did not arrive")


def verify_serving(stack):
    """Compare every field and published version, including stale or missing accounts."""
    gold = stack.api("/gold/account_facts")
    serving = json.loads(stack.sql("""
        SELECT coalesce(json_agg(a ORDER BY account_id), '[]') FROM serving.account_features a
    """))
    expected = sorted(({**row, "gold_version": gold["gold_version"]} for row in gold["rows"]),
                      key=lambda row: row["account_id"])
    if not expected or serving != expected:
        raise AssertionError("Published Gold and serving differ or snapshot is empty")
    print("Gold = serving for", len(serving), "accounts, gold_version", gold["gold_version"], flush=True)


def verify(stack):
    print("UTC", datetime.now(timezone.utc).isoformat(), "run", stack.run_id, flush=True)
    status_url = "http://127.0.0.1:28115/connectors/day28/status"
    for _ in range(90):
        try:
            with urlopen(status_url, timeout=5) as response:
                status = json.load(response)
            if status["connector"]["state"] == "RUNNING" and status["tasks"] and all(
                task["state"] == "RUNNING" for task in status["tasks"]
            ):
                break
        except (URLError, TimeoutError):
            pass
        time.sleep(2)
    else:
        raise RuntimeError("Connector/tasks not RUNNING")
    print("Connector and task RUNNING", flush=True)

    def snapshot_complete():
        return int(stack.sql("SELECT count(*) FROM serving.account_features")) == int(stack.sql("SELECT count(*) FROM crm.accounts"))

    stack.update(snapshot_complete)
    before = stack.api("/tables")
    baseline = stack.api("/publication")["gold_version"]
    current = int(stack.sql("SELECT count(*) FROM crm.accounts"))
    print("Snapshot", current, "accounts; Delta versions/rows", before, flush=True)
    for _ in range(2):
        assert not stack.step("bronze")["changed"], "Run against an idle lab source"
    assert before["bronze/cdc"] == stack.api("/tables")["bronze/cdc"]
    assert stack.api("/publication")["gold_version"] == baseline
    print("Replay retained Bronze rows and Gold version", baseline, flush=True)

    suffix = uuid.uuid4().int
    account, order = f"C-{suffix}", f"O-{suffix}"
    stack.sql(f"""BEGIN;
        INSERT INTO crm.accounts VALUES ('{account}','CDC verification','Test','sme','active',100000000,now());
        INSERT INTO erp.orders VALUES ('{order}','{account}',33000000,'paid',now());
        COMMIT;""")
    try:
        def amount():
            try:
                return stack.api("/facts/"+account)["confirmed_total_vnd"] == 33000000
            except HTTPError as e:
                if e.code != 404:
                    raise
                return False

        stack.update(amount)
        version = stack.api("/facts/"+account)["gold_version"]
        assert version > baseline
        assert stack.sql(f"SELECT confirmed_total_vnd FROM serving.account_features WHERE account_id='{account}'") == "33000000"
        stack.sql(f"UPDATE crm.accounts SET credit_vnd=401000000 WHERE id='{account}'")
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            stack.step("bronze")
            stack.step("silver")
            try:
                stack.step("contract")
            except HTTPError as e:
                assert e.code == 422 and "credit_cap" in json.load(e)["detail"]["failed"]
                break
            time.sleep(1)
        else:
            raise AssertionError("Expected credit_cap violation")
        assert stack.api("/publication")["gold_version"] == version
        assert stack.api("/facts/"+account)["credit_vnd"] == 100000000
        print("Contract credit_cap -> HTTP 422; published version retained", version, flush=True)
        stack.sql(f"UPDATE crm.accounts SET credit_vnd=110000000 WHERE id='{account}'")
        # The rejected revision may still be pending until its correction reaches Kafka.
        for _ in range(60):
            try:
                stack.update(lambda: stack.api("/facts/"+account)["credit_vnd"] == 110000000)
                break
            except HTTPError as e:
                if e.code != 422:
                    raise
                time.sleep(1)
        assert stack.api("/facts/"+account)["gold_version"] > version
        print("Correction published", stack.api("/facts/"+account)["gold_version"], flush=True)
    finally:
        stack.sql(f"DELETE FROM crm.accounts WHERE id='{account}'")
    stack.update(lambda: stack.sql(f"SELECT count(*) FROM serving.account_features WHERE account_id='{account}'") == "0")
    try:
        stack.api("/facts/"+account)
    except HTTPError as e:
        assert e.code == 404
    else:
        raise AssertionError("Deleted account remains in Gold")
    events = stack.api("/lineage/events?limit=100")["events"]
    kinds = {event["eventType"] for event in events if event["airflow_run_id"] == stack.run_id}
    assert {"START", "FAIL", "COMPLETE"} <= kinds
    print("Delete removed account from published Gold and serving; lineage", sorted(kinds), flush=True)
    verify_serving(stack)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, default=Path(".work/data.env"))
    parser.add_argument('--integrated',action='store_true')
    parser.add_argument("--serving-only", action="store_true", help="Read-only comparison of published Gold and PostgreSQL")
    args=parser.parse_args()
    stack = Stack(args.env_file, args.integrated)
    if args.serving_only:
        verify_serving(stack)
    else:
        verify(stack)
