"""Collect live metadata, not container env/logs. Run after make up."""

import json
import os
import subprocess
import urllib.request
from datetime import datetime, timezone

from checks import states
from orchestrate import ROOT, dc


def query(path):
    with urllib.request.urlopen("http://127.0.0.1:28106" + path, timeout=10) as r:
        return json.load(r)["data"]


def main():
    now = datetime.now(timezone.utc)
    d = ROOT / "evidence"
    d.mkdir(exist_ok=True)
    data = states(dc)
    safe = [
        {k: r.get(k) for k in ("Name", "Service", "State", "Health", "ExitCode")}
        for r in data
    ]
    ids = dc("ps", "-q", capture_output=True, text=True).stdout.splitlines()
    stats = (
        subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{json .}}", *ids],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        if ids
        else ""
    )
    targets = query("/api/v1/targets")["activeTargets"]
    rules = query("/api/v1/rules")["groups"]
    report = {
        "timestamp": now.isoformat(),
        "compose_project": os.getenv("COMPOSE_PROJECT_NAME","vin-day28"),
        "low_memory_profile": os.getenv("DAY28_LOW_MEMORY")=="1",
        "containers": safe,
        "docker_stats": [json.loads(x) for x in stats.splitlines() if x.strip()],
        "targets": [
            {"job": t["labels"]["job"], "health": t["health"]} for t in targets
        ],
        "rules": [
            {
                "name": g["name"],
                "rules": [
                    {"name": r["name"], "health": r["health"], "state": r.get("state")}
                    for r in g["rules"]
                ],
            }
            for g in rules
        ],
    }
    dest = d / ("platform-" + now.strftime("%Y%m%dT%H%M%SZ") + ".json")
    dest.write_text(json.dumps(report, indent=2) + "\n")
    print(dest.name)


if __name__ == "__main__":
    main()
