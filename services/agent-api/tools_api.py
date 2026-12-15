import json
import os
import time
import uuid

import httpx
from fastapi import HTTPException
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from opentelemetry.propagate import inject

env = os.environ
human = {"viewer", "analyst", "admin"}
edit = {"analyst", "admin"}
roles = {
    "describe_dataset": human | {"research"},
    "read_crm": human,
    "read_erp": edit,
    "query_gold": human,
    "get_lineage": human,
    "get_document": human | {"research"},
    "search_documents": human | {"research"},
    "create_credit_request": edit,
    "run_python": human,
    "ask_research_agent": edit,
}
cache = {}
_http = None


def _client():
    global _http
    if _http is None or _http.is_closed:
        _http = httpx.AsyncClient(timeout=240)
    return _http


async def mcp(token, role, name=None, args=None):
    if not name and role in cache and cache[role][0] > time.monotonic():
        return cache[role][1]
    headers = {"Authorization": "Bearer " + env["LITELLM_API_KEY"]}
    inject(headers)
    for server in ("data", "knowledge", "actions"):
        headers[f"x-mcp-{server}-authorization"] = "Bearer " + token
    result = None
    async with (
        streamablehttp_client(env["MCP_URL"], headers=headers, timeout=100) as (
            reader,
            writer,
            _,
        ),
        ClientSession(reader, writer) as s,
    ):
        await s.initialize()
        if name:
            result = await s.call_tool(name, args)
        else:
            tools = {}
            for tool in (await s.list_tools()).tools:
                short = tool.name
                for alias in ("data", "knowledge", "actions"):
                    for sep in ("-", "__", "_", "."):
                        if tool.name.startswith(alias + sep):
                            short = tool.name.removeprefix(alias + sep)
                            break
                if short in roles:
                    tools[short] = tool
            if len(tools) == 8:
                cache[role] = (time.monotonic() + 300, tools)
            return tools
    if result.isError:
        if "Forbidden" in str(result.content):
            raise HTTPException(403, "Forbidden")
        raise HTTPException(422, "Tool failed")
    if result.structuredContent is not None:
        return result.structuredContent
    if not result.content:
        raise HTTPException(502, "Empty tool response")
    try:
        return json.loads(result.content[0].text)
    except (IndexError, ValueError, TypeError):
        raise HTTPException(502, "Invalid tool response") from None


async def internal(service, path, payload=None):
    r = await _client().request(
        "POST" if payload else "GET",
        env[service + "_URL"].rstrip("/") + path,
        json=payload,
        headers={"Authorization": "Bearer " + env[service + "_TOKEN"]},
    )
    r.raise_for_status()
    return r.json()


async def invoke(token, role, name, args):
    if name not in roles:
        raise HTTPException(404, "Unknown tool")
    if role not in roles[name]:
        raise HTTPException(403, "Forbidden")
    if name == "run_python":
        code = args.get("code")
        if not isinstance(code, str) or not 1 <= len(code) <= 8000:
            raise HTTPException(422, "Invalid code")
        return await internal("SANDBOX", "/run", {"code": code})
    if name == "ask_research_agent":
        question = args.get("question")
        if not isinstance(question, str) or not question.strip():
            raise HTTPException(422, "Invalid question")
        mid = uuid.uuid4().hex
        response = await internal(
            "A2A",
            "/",
            {
                "jsonrpc": "2.0",
                "id": mid,
                "method": "message/send",
                "params": {
                    "message": {
                        "kind": "message",
                        "role": "user",
                        "messageId": mid,
                        "parts": [{"kind": "text", "text": question}],
                    },
                    "configuration": {"blocking": True},
                },
            },
        )
        task = response.get("result", {})
        if task.get("status", {}).get("state") != "completed":
            raise HTTPException(502, "Research failed")
        return {
            a["name"]: a["parts"][0].get("text", a["parts"][0].get("data"))
            for a in task["artifacts"]
        }
    tools = await mcp(token, role)
    if name not in tools:
        raise HTTPException(503, "MCP unavailable")
    return await mcp(token, role, tools[name].name, args)
