"""Check all seven MCP tools against the running stack and its mounted seed data."""
import argparse
import json
import os
import time
from pathlib import Path

import httpx
import jwt
from dotenv import dotenv_values


def verify(env_file, seed_dir):
    config = {**dotenv_values(env_file), **os.environ}
    api_host=os.getenv("DAY28_API_HOST","127.0.0.1")

    def call(server, name, args, role="viewer", denied=False):
        now = int(time.time())
        token = jwt.encode(dict(iss="vin-day28", sub="verify-read-tools", role=role, iat=now, exp=now+120),
                           config["JWT_SECRET"], algorithm="HS256")
        port = {"data": 28112, "knowledge": 28113}[server]
        url=f"http://mcp-{server}:8000/mcp" if os.getenv("DAY28_MCP_INTERNAL")=="1" else f"http://{api_host}:{port}/mcp"
        response = httpx.post(url, timeout=90,
            headers={"Authorization": "Bearer "+token, "Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        response.raise_for_status()
        result = response.json()["result"]
        assert result["isError"] == denied, result["content"]
        if denied:
            assert "Forbidden" in str(result["content"])
            return
        return result["structuredContent"]

    assert "account_facts" in call("data", "describe_dataset", {}, "research")
    crm = call("data", "read_crm", {"limit": 1})["rows"][0]
    account_id = crm["id"]
    fact = call("data", "query_gold", {"account_id": account_id})
    assert fact["credit_vnd"] == crm["credit_vnd"]
    assert call("data", "get_lineage", {"limit": 1})["events"]
    call("data", "read_erp", {"limit": 1}, denied=True)
    assert call("data", "read_erp", {"limit": 1}, "analyst")["rows"]
    print(f"5 MCP Data tools passed; account={account_id}, gold_version={fact['gold_version']}; viewer denied ERP", flush=True)

    docs = json.loads((seed_dir/"documents.json").read_bytes())
    private = next(d for d in docs if d["min_role"] == "analyst")
    for role in ("viewer", "research"):
        assert call("knowledge", "get_document", {"doc_id": private["id"]}, role)["document"] is None
    assert call("knowledge", "get_document", {"doc_id": private["id"]}, "analyst")["document"]["content"] == private["content"]
    question = "Điều kiện nâng hạn mức tín dụng cho khách hàng là gì?"
    hits = call("knowledge", "search_documents", {"query": question, "top_k": 4})["documents"]
    source = {d["id"]: d for d in docs}
    assert hits and all(h["min_role"] == "viewer" and h["content"] == source[h["doc_id"]]["content"] for h in hits)
    eligibility = next(d for d in docs if d["category"] == "credit" and "điều kiện" in d["title"].casefold())
    assert eligibility["id"] in {h["doc_id"] for h in hits}
    filtered = call("knowledge", "search_documents", {"query": question, "top_k": 20, "category": "credit"})["documents"]
    assert filtered and all(h["category"] == "credit" and h["min_role"] == "viewer" for h in filtered)
    print("2 MCP Knowledge tools passed; role and category filters; semantic results", [h["doc_id"] for h in hits])
    approval = next(d for d in docs if d["category"] == "credit" and "phê duyệt" in d["title"].casefold())
    results = call("knowledge", "search_documents", {
        "query": "Ai được phê duyệt hạn mức tín dụng?", "top_k": 4
    })["documents"]
    assert any(h["doc_id"] == approval["id"] and h["content"] == approval["content"] for h in results)
    assert all(h["min_role"] == "viewer" and h["content"] == source[h["doc_id"]]["content"] for h in results)
    print("CP3 approval policy", approval["id"], "in unfiltered top 4", [h["doc_id"] for h in results])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, default=Path(".work/data.env"))
    parser.add_argument("--seed-dir", type=Path, default=Path(".work/data"))
    args = parser.parse_args()
    verify(args.env_file, args.seed_dir)
