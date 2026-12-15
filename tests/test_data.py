"""Regression tests for the data slice, without a broker or embedding service."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import jwt
import pyarrow as pa
from deltalake import DeltaTable, write_deltalake
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"data"))
import cdc
import generate
import knowledge
import mcp_read
import transforms as tr
from lake import Lake
from vector_api import document_filter


class LocalLake(Lake):
    def __init__(self, root):
        self.root = root
        self.objects = {}

    def table(self, name, version=None):
        return DeltaTable(str(self.root/name), version=version)

    def write(self, name, table, mode="overwrite"):
        write_deltalake(str(self.root/name), table, mode=mode)

    def get(self, key, default=None):
        return self.objects.get(key, default)

    def put(self, key, value):
        self.objects[key] = value


class DataTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.lake = LocalLake(self.root/"delta")

    def test_seed_and_documents(self):
        generate.generate(13, self.root/"a")
        generate.generate(13, self.root/"b")
        for file in (self.root/"a").iterdir():
            self.assertEqual(file.read_bytes(), (self.root/"b"/file.name).read_bytes())
        generate.generate(14, self.root/"b")
        self.assertNotEqual((self.root/"a/accounts.csv").read_bytes(), (self.root/"b/accounts.csv").read_bytes())
        path = self.root/"a/documents.json"
        with patch.dict(os.environ, DOCUMENTS_FILE=str(path)):
            knowledge.docs_bronze(self.lake)
            knowledge.docs_silver(self.lake)
            tr.check(self.lake, "documents", "original")
            docs = json.loads(path.read_bytes())
            self.assertGreaterEqual(len(docs), 40)
            docs.pop()
            docs[0]["min_role"] = "unknown"
            path.write_text(json.dumps(docs), encoding="utf-8")
            knowledge.docs_bronze(self.lake)
            knowledge.docs_bronze(self.lake)
            self.assertEqual(len(self.lake.read("bronze/documents")), 2)
            knowledge.docs_silver(self.lake)
            with self.assertRaises(tr.ContractViolation):
                tr.check(self.lake, "documents", "invalid")
            with self.assertRaises(tr.ContractViolation):
                knowledge.docs_embed(self.lake)

    def test_delta_replay_contract_repair_and_delete(self):
        account = dict(id="C-9", credit_vnd=25000000, segment="sme", status="active", region="Huế", display_name="A")
        def append(topic, record, offset, op="c"):
            key = record["id"]
            msg = SimpleNamespace(key=lambda: json.dumps({"id": key}).encode(), partition=lambda: 0, offset=lambda: offset,
                    topic=lambda: topic, value=lambda: json.dumps(dict(op=op, after=record, source={"ts_ms": 1000})).encode())
            self.lake.write("bronze/cdc", pa.Table.from_pylist([cdc.decode(msg)], schema=cdc.EVENT), mode="append")

        append("vin.crm.accounts", account, 0)
        for i, (status, amount) in enumerate([("draft", 9), ("confirmed", 12), ("paid", 7)]):
            append("vin.erp.orders", dict(id=f"O-{i}", account_id="C-9", status=status, amount_vnd=amount), i)
        for i in range(2):
            append("vin.erp.credit_requests", dict(id=f"R-{i}", account_id="C-9", idempotency_key=f"key-{i}",
                                                  requested_vnd=1, status="submitted", reason="lab"), i)
        tr.silver(self.lake)
        tr.check(self.lake, "cdc", "initial")
        tr.gold(self.lake)
        self.assertFalse(tr.silver(self.lake)["changed"])
        self.assertFalse(tr.gold(self.lake)["changed"])
        facts = self.lake.read("gold/account_facts").to_pylist()[0]
        self.assertEqual((facts["confirmed_total_vnd"], facts["confirmed_orders"], facts["open_requests"]), (19, 2, 2))
        append("vin.crm.accounts", {**account, "credit_vnd": 401000000}, 1, "u")
        tr.silver(self.lake)
        with self.assertRaises(tr.ContractViolation):
            tr.check(self.lake, "cdc", "invalid")
        with self.assertRaises(tr.ContractViolation):
            tr.gold(self.lake)
        self.assertEqual(self.lake.version("gold/account_facts"), 0)
        self.assertEqual(self.lake.get("quarantine/contracts/cdc/invalid.json")["failed"], {"credit_cap": 1})
        append("vin.crm.accounts", {**account, "credit_vnd": 400000000}, 2, "u")
        append("vin.erp.orders", {"id": "O-2"}, 3, "d")
        tr.silver(self.lake)
        tr.check(self.lake, "cdc", "fixed")
        tr.gold(self.lake)
        updated = self.lake.read("gold/account_facts").to_pylist()[0]
        self.assertEqual((updated["confirmed_total_vnd"], updated["credit_vnd"]), (12, 400000000))

    def test_mcp_identity_tool_roles_and_document_filter(self):
        import time
        import secrets
        secret = secrets.token_hex(32)
        def token(role, ttl=120):
            now = int(time.time())
            return jwt.encode(dict(iss="vin-day28", sub="test", role=role, exp=now+ttl, iat=now), secret, algorithm="HS256")
        def rpc(client, bearer, method, params):
            return client.post("/mcp", headers={"Authorization": "Bearer "+bearer,
                "Accept": "application/json, text/event-stream"}, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        with patch.dict(os.environ, JWT_SECRET=secret), TestClient(mcp_read.create_app("data"), base_url="http://localhost:8000") as client:
            self.assertEqual(rpc(client, token("viewer", -1), "tools/list", {}).status_code, 401)
            self.assertEqual(rpc(client, token("unknown"), "tools/list", {}).status_code, 403)
            listed = rpc(client, token("viewer"), "tools/list", {}).json()["result"]["tools"]
            self.assertEqual(len(listed), 5)
            reply = rpc(client, token("viewer"), "tools/call", {"name": "read_erp", "arguments": {}}).json()["result"]
            self.assertTrue(reply["isError"])
            self.assertIn("Forbidden", str(reply))
            reply = rpc(client, token("research"), "tools/call", {"name": "describe_dataset", "arguments": {}}).json()["result"]
            self.assertFalse(reply["isError"])
        with patch.dict(os.environ, JWT_SECRET=secret), TestClient(mcp_read.create_app("knowledge"), base_url="http://localhost:8000") as client:
            with patch("mcp_read.qdrant", return_value={"points": []}) as request:
                reply = rpc(client, token("research"), "tools/call", {"name": "get_document", "arguments": {"doc_id": "DOC-CREDIT-01"}})
                self.assertFalse(reply.json()["result"]["isError"])
                self.assertEqual(request.call_args.args[2]["filter"], document_filter("viewer", doc_id="DOC-CREDIT-01"))


if __name__ == "__main__":
    unittest.main()
