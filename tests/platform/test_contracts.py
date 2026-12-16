"""Regression checks for platform configuration and acceptance parsing."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import acceptance_runner as suite
from checks import CORE, JOBS

try:
    import yaml
except ImportError:
    yaml = None


class Parsing(unittest.TestCase):
    def test_vnd_formats(self):
        self.assertTrue(suite.has_amount("1,25 tỷ đồng", 1250000000))
        self.assertTrue(suite.has_amount("1.250.000.000 VND", 1250000000))
        self.assertFalse(suite.has_amount("12 triệu", 2_000_000))
        self.assertFalse(suite.has_amount("không có thông tin", 0))

    def test_fractional_billion_precision(self):
        self.assertTrue(suite.has_amount("12.309 tỷ VND", 12_309_000_000))
        self.assertTrue(suite.has_amount("16,330 tỷ", 16_330_000_000))
        self.assertFalse(suite.has_amount("12.309 tỷ", 12_309_000))
        self.assertFalse(suite.has_amount("12.309 tỷ", 12_309_000_000_000))
        self.assertFalse(suite.has_amount("12.308 tỷ", 12_309_000_000))

    def test_ids_are_not_numbers(self):
        self.assertFalse(suite.has_amount("C-1234", 1234))
        self.assertFalse(suite.policy_numbers("[DOC-TEST-01]"))
        self.assertEqual(
            suite.policy_numbers("17 đơn trong 43 ngày, 12%"),
            {(17, "đơn"), (43, "ngày"), (12, "%")},
        )

    def test_caps_preserve_segment(self):
        self.assertEqual(
            suite.segment_caps("mid 1,2 tỷ, SME 91 triệu"),
            {"mid": 1200000000, "sme": 91000000},
        )
        self.assertNotEqual(
            suite.segment_caps("mid 91 triệu, sme 1,2 tỷ"),
            suite.segment_caps("sme 91 triệu, mid 1,2 tỷ"),
        )

    def test_document_codes(self):
        self.assertEqual(suite.doc_ids("[DOC-OPS-34] [DOC-OPS-34]"), {"DOC-OPS-34"})
        self.assertFalse(suite.doc_ids("DOC-OPS"))


@unittest.skipIf(yaml is None, "install PyYAML")
class Configuration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compose = yaml.safe_load((suite.ROOT / "compose.yaml").read_bytes())
        cls.services = cls.compose["services"]

    def test_generator_sync(self):
        from build_compose import root

        self.assertEqual(root, self.compose)

    def test_profiles(self):
        for name, service in self.services.items():
            if name not in ("qdrant", "register-cdc"):
                self.assertIn("healthcheck", service, name)
            for dependency in service.get("depends_on", {}):
                child = self.services[dependency]
                self.assertTrue(
                    set(service["profiles"]) <= set(child["profiles"]), name
                )
                self.assertTrue(set(service["networks"]) & set(child["networks"]), name)
        self.assertEqual(
            set(self.services) - CORE - JOBS,
            {"airflow", "airflow-scheduler", "vllm-embedding", "register-cdc"},
        )

    def test_isolation(self):
        self.assertEqual(self.services["sandbox-runner"]["networks"], ["sandbox-net"])
        self.assertEqual(
            {k for k, v in self.services.items() if "models" in v["networks"]},
            {"litellm", "vllm-embedding"},
        )
        self.assertEqual(self.services["vllm-embedding"]["networks"], ["models"])
        self.assertNotIn("ports", self.services["vllm-embedding"])
        self.assertFalse(
            self.services["postgres"]["volumes"][-1]["bind"]["create_host_path"]
        )

    def test_keys(self):
        for name, service in self.services.items():
            env = service.get("environment", {})
            self.assertEqual("LITELLM_MASTER_KEY" in env, name == "litellm")
            self.assertEqual(
                "SANDBOX_TOKEN" in env, name in ("agent-api", "sandbox-runner")
            )
        keys = [
            v["environment"]["LITELLM_API_KEY"]
            for v in self.services.values()
            if "LITELLM_API_KEY" in v.get("environment", {})
        ]
        self.assertEqual(len(set(keys)), 4)

    def test_scrape_jobs(self):
        conf = yaml.safe_load(
            (suite.ROOT / "observability/prometheus/prometheus.yml").read_bytes()
        )
        jobs = {r["job_name"]: r for r in conf["scrape_configs"]}
        self.assertEqual(set(jobs), JOBS)
        self.assertEqual(jobs["litellm"]["metrics_path"], "/metrics/")
        for job in JOBS:
            self.assertTrue(
                set(self.services[job]["networks"])
                & set(self.services["prometheus"]["networks"]),
                job,
            )
        d = json.loads(
            (suite.ROOT / "observability/grafana/dashboards/day28.json").read_bytes()
        )
        for panel in d["panels"]:
            self.assertEqual(panel["datasource"]["uid"], "day28-prom")
            self.assertTrue(panel["targets"][0]["expr"])
