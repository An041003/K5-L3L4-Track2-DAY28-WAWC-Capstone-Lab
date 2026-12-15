"""Regression coverage for integration boundaries, using the Data unit environment."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))
from starlette.testclient import TestClient
import mcp_read
import pipeline
import cdc
from types import SimpleNamespace


class MetricsAccess(unittest.TestCase):
    def test_mcp_scrape_credential_cannot_call_tools(self):
        for kind in ("data", "knowledge"):
            with patch.dict(
                os.environ,
                METRICS_TOKEN="integration-test-token",
                JWT_SECRET="test-jwt-secret-value-at-least-32-chars",
            ):
                with TestClient(
                    mcp_read.create_app(kind), base_url="http://localhost:8000"
                ) as client:
                    self.assertEqual(client.get("/metrics").status_code, 401)
                    header = {"Authorization": "Bearer integration-test-token"}
                    self.assertEqual(
                        client.get("/metrics", headers=header).status_code, 200
                    )
                    self.assertEqual(
                        client.post("/mcp", headers=header, json={}).status_code, 401
                    )

    def test_pipeline_scrape_credential_cannot_publish(self):
        with patch.dict(
            os.environ,
            METRICS_TOKEN="integration-test-token",
            PIPELINE_TOKEN="pipeline-test-token",
        ):
            client = TestClient(pipeline.app)
            self.assertEqual(client.get("/metrics").status_code, 401)
            header = {"Authorization": "Bearer integration-test-token"}
            self.assertEqual(client.get("/metrics", headers=header).status_code, 200)
            self.assertEqual(
                client.post(
                    "/steps/publish",
                    headers=header,
                    json={"airflow_run_id": "regression"},
                ).status_code,
                401,
            )


class PartitionContract(unittest.TestCase):
    def test_partition_change_fails_before_consumption(self):
        consumer = SimpleNamespace(
            list_topics=lambda timeout: SimpleNamespace(
                topics={
                    t: SimpleNamespace(error=None, partitions={0: None, 1: None})
                    for t in cdc.TOPICS
                }
            ),
            close=lambda: None,
        )
        lake = SimpleNamespace(get=lambda *args: {}, version=lambda name: -1)
        with (
            patch.dict(os.environ, KAFKA_BOOTSTRAP="unused"),
            patch("cdc.Consumer", return_value=consumer),
        ):
            with self.assertRaisesRegex(RuntimeError, "one partition"):
                cdc.bronze(lake)


if __name__ == "__main__":
    unittest.main()
