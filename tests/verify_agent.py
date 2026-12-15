"""Check the local gateway and CRM against a live Data + Agent stack."""

import json
import re
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path


def post(port, path, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/{path}", json.dumps(body).encode(), headers=headers
    )
    with urllib.request.urlopen(req, timeout=300) as response:
        return json.load(response)


def expect_error(code, port, path, body, token=None):
    try:
        post(port, path, body, token)
    except urllib.error.HTTPError as exc:
        if exc.code != code:
            raise
    else:
        raise AssertionError(f"{path} should have returned {code}")


def approvals(analyst, viewer, account):
    tid = uuid.uuid4().hex
    request = {
        "thread_id": tid,
        "message": f"Tạo yêu cầu nâng hạn mức 120000000 VND cho {account}, lý do lab {tid}",
    }
    resume = {"thread_id": tid, "approve": True}
    ids = []
    for choice in (False, True, True):
        paused = post(28101, "chat", request, analyst)
        assert paused["status"] == "approval_required"
        assert paused["interrupt"]["account_id"] == account
        assert "create_credit_request" not in paused["tool_calls"]
        expect_error(403, 28101, "chat/resume", resume, viewer)
        result = post(28101, "chat/resume", dict(resume, approve=choice), analyst)
        assert result["status"] == "done"
        assert ("create_credit_request" in result["tool_calls"]) == choice
        if choice:
            ids.append(re.search(r"\bR-\d+\b", result["answer"])[0])
        expect_error(409, 28101, "chat/resume", resume, analyst)
    assert ids[0] == ids[1]
    print("Approval, rejection, replay OK")


def sandbox(analyst):
    for code, ok in [
        ("print(sum(range(101)))", True),
        ("import socket; socket.create_connection(('example.com', 443), 2)", False),
    ]:
        result = post(
            28101, "tools/call", {"tool": "run_python", "args": {"code": code}}, analyst
        )["result"]
        assert result["runtime"] and not result["timed_out"]
        if ok:
            assert result["exit_code"] == 0 and result["stdout"].strip() == "5050"
        else:
            assert result["exit_code"] != 0 and "socket" in result["stderr"]
    print("Sandbox calculation and network isolation OK")


def main():
    env = dict(
        line.split("=", 1)
        for file in ("data.env", "agent.env")
        for line in (Path(".work") / file).read_text().splitlines()
        if "=" in line
    )
    for name, alias in [
        ("AGENT_LLM_KEY", "llm"),
        ("RESEARCH_LLM_KEY", "llm"),
        ("EMBED_API_KEY", "embed"),
    ]:
        req = urllib.request.Request(
            "http://127.0.0.1:28108/v1/models",
            headers={"Authorization": "Bearer " + env[name]},
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            assert {row["id"] for row in json.load(response)["data"]} == {alias}
    print("Virtual key scopes OK")
    reply = post(
        28108,
        "v1/chat/completions",
        {
            "model": "llm",
            "max_tokens": 2048,
            "temperature": 0,
            "messages": [
                {
                    "role": "user",
                    "content": "Xin chào, trả lời bằng một câu tiếng Việt. /no_think",
                }
            ],
        },
        env["AGENT_LLM_KEY"],
    )
    assert reply["choices"][0]["message"]["content"].strip()
    tokens = {}
    expect_error(401, 28101, "chat", {"message": "hello"})
    for role in ("analyst", "viewer"):
        token = post(
            28101,
            "auth/login",
            {"username": role, "password": env[role.upper() + "_PASSWORD"]},
        )["access_token"]
        tokens[role] = token
        expect_error(403, 28101, "tools/call", {"tool": "create_credit_request"}, token)
        if role == "viewer":
            expect_error(403, 28101, "tools/call", {"tool": "read_erp"}, token)
        row = post(
            28101, "tools/call", {"tool": "read_crm", "args": {"limit": 1}}, token
        )["result"]["rows"][0]
        answer = post(
            28101, "chat", {"message": f"Hạn mức của {row['id']} là bao nhiêu?"}, token
        )
        assert "read_crm" in answer["tool_calls"]
        assert (
            row["display_name"] in answer["answer"]
            and row["region"] in answer["answer"]
        )
        assert str(row["credit_vnd"]) in answer["answer"].replace(".", "").replace(
            ",", ""
        )
        print(role, "CRM OK")
    sandbox(tokens["analyst"])
    if "--write-test" in sys.argv:
        approvals(tokens["analyst"], tokens["viewer"], row["id"])


if __name__ == "__main__":
    main()
