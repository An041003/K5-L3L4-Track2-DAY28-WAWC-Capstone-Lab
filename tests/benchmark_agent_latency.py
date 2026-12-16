"""Measure only live open-ended chats, preserving quality checks and the SLO."""

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


def query(expression):
    with urlopen(
        "http://127.0.0.1:28106/api/v1/query?" + urlencode({"query": expression}),
        timeout=10,
    ) as response:
        rows = json.load(response)["data"]["result"]
    return float(rows[0]["value"][1]) if rows else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    started = datetime.now(UTC).isoformat()
    rounds = []
    for i in range(args.rounds):
        variant_path = Path("evidence") / (
            "agent-variants-"
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            + f"-{i + 1}.json"
        )
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "tests/verify_agent_variants.py"],
            check=False,
            env={**os.environ, "VARIANT_EVIDENCE_PATH": str(variant_path)},
        )
        samples = json.loads(variant_path.read_text(encoding="utf8"))
        rounds.append(
            {"round": i + 1, "exit_code": result.returncode, "samples": samples}
        )
    # Allow the next regular scrape/rule evaluation to include the final chat.
    # This does not reset the histogram or change its five-minute window.
    import time

    time.sleep(12)
    metrics = {
        "p95_5m_seconds": query("day28:latency_p95_5m"),
        "chat_increase_5m": query("sum(increase(day28_agent_chat_seconds_count[5m]))"),
        "targets_up": query("sum(up)"),
    }
    latencies = sorted(s["seconds"] for r in rounds for s in r["samples"])
    position = (len(latencies) - 1) * 0.95
    index = int(position)
    sample_p95 = latencies[index] + (
        latencies[min(index + 1, len(latencies) - 1)] - latencies[index]
    ) * (position - index)
    quality = all(
        r["exit_code"] == 0 and all(s["passed"] for s in r["samples"]) for r in rounds
    )
    slo = (
        metrics["chat_increase_5m"] is not None
        and metrics["chat_increase_5m"] >= 5
        and metrics["p95_5m_seconds"] is not None
        and metrics["p95_5m_seconds"] < 20
        and sample_p95 < 20
    )
    report = {
        "started": started,
        "finished": datetime.now(UTC).isoformat(),
        "rounds": rounds,
        "metrics": metrics,
        "sample_p95_linear_seconds": sample_p95,
        "quality_passed": quality,
        "slo_passed": slo,
    }
    path = Path("evidence") / (
        "agent-latency-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + ".json"
    )
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print(
        json.dumps(
            {
                "evidence": str(path),
                "metrics": metrics,
                "quality_passed": quality,
                "slo_passed": slo,
            }
        ),
        flush=True,
    )
    return 0 if quality and slo else 1


if __name__ == "__main__":
    sys.exit(main())
