import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
try:
    import yaml
except ImportError:
    yaml = None


class StaticChecks(unittest.TestCase):
    def test_python_syntax(self):
        for folder in ["infra", "services/sandbox-runner", "tests"]:
            for p in (ROOT / folder).rglob("*.py"):
                ast.parse(p.read_text(encoding="utf-8"), filename=str(p))

    def test_dashboard(self):
        d = json.loads(
            (ROOT / "observability/grafana/dashboards/day28.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertGreaterEqual(len(d["panels"]), 12)
        self.assertEqual(len({p["id"] for p in d["panels"]}), len(d["panels"]))

    @unittest.skipIf(yaml is None, "install PyYAML for structured YAML checks")
    def test_compose(self):
        d = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
        s = d["services"]
        self.assertEqual(len(s), 23)
        self.assertEqual(d["name"], "vin-day28")
        self.assertEqual(s["register-cdc"]["restart"], "no")
        for n, x in s.items():
            self.assertIn("mem_limit", x, n)
            for p in x.get("ports", []):
                self.assertTrue(p.startswith("127.0.0.1:28"), (n, p))
        self.assertNotIn("ports", s["sandbox-runner"])
        self.assertTrue(d["networks"]["sandbox-net"]["internal"])
        self.assertTrue(d["networks"]["models"]["internal"])
        self.assertEqual(
            [
                n
                for n, x in s.items()
                if any("docker.sock" in v for v in x.get("volumes", []))
            ],
            ["sandbox-runner"],
        )
        self.assertEqual([n for n, x in s.items() if "env_file" in x], ["litellm"])

    @unittest.skipIf(yaml is None, "install PyYAML for structured YAML checks")
    def test_prometheus(self):
        c = yaml.safe_load(
            (ROOT / "observability/prometheus/prometheus.yml").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(len(c["scrape_configs"]), 10)
        r = yaml.safe_load(
            (ROOT / "observability/prometheus/slo.yaml").read_text(encoding="utf-8")
        )
        alerts = [x["alert"] for g in r["groups"] for x in g["rules"] if "alert" in x]
        self.assertEqual(len(alerts), 5)

    def test_no_local_secrets(self):
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".env", ignore)
        self.assertIn(".llm.env", ignore)
        self.assertIn(".work/", ignore)
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
            if (
                "=" in line
                and not line.startswith("#")
                and not line.startswith("SANDBOX_RUNTIME=")
            ):
                self.assertEqual(line.split("=", 1)[1], "")


if __name__ == "__main__":
    unittest.main()
