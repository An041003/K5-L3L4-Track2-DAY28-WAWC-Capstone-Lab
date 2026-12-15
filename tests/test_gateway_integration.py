"""Regression checks for Agent grants and Platform embedding-only startup."""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "infra"))
import orchestrate


def test_embedding_only_does_not_require_agent_servers():
    calls = []

    def request(url, method="GET", body=None, headers=None):
        calls.append((url, body))
        assert url.endswith("/key/generate")
        assert body["models"] == ["embed"]
        return {"key": "sk-unit-embed"}

    with (
        patch.object(orchestrate, "read", return_value={}),
        patch.object(orchestrate, "write"),
        patch.object(orchestrate, "req", side_effect=request),
    ):
        orchestrate.gateway(
            {"LITELLM_MASTER_KEY": "sk-unit-master"}, embedding_only=True
        )
    assert len(calls) == 2


def test_existing_agent_key_receives_mcp_grants():
    grants = []
    saved = {
        name: "sk-unit-" + name
        for name in (
            "AGENT_LLM_KEY",
            "RESEARCH_LLM_KEY",
            "PIPELINE_LLM_KEY",
            "KNOWLEDGE_LLM_KEY",
        )
    }

    def request(url, method="GET", body=None, headers=None):
        if url.endswith("/v1/models"):
            return {"data": []}
        if url.endswith("/v1/mcp/server"):
            return [
                {"server_name": name, "server_id": name + "-id"}
                for name in ("data", "knowledge", "actions")
            ]
        assert url.endswith("/key/update") and method == "POST"
        grants.append(body)
        return {}

    with (
        patch.object(orchestrate, "read", return_value=saved),
        patch.object(orchestrate, "write") as write,
        patch.object(orchestrate, "req", side_effect=request),
    ):
        orchestrate.gateway({"LITELLM_MASTER_KEY": "sk-unit-master"})
    assert grants == [
        {
            "key": saved["AGENT_LLM_KEY"],
            "object_permission": {
                "mcp_servers": ["data-id", "knowledge-id", "actions-id"]
            },
        }
    ]
    write.assert_not_called()
