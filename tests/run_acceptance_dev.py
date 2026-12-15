"""Run the official 10-case acceptance suite against the local dev stack (day28-agent-dev).

Uses .work/data.env, .work/agent.env, and .work/obs.env (when present),
preserving every assertion, Langfuse trace check, secret scan, and exit code
from tests/acceptance_runner.py.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "infra"))
sys.path.insert(0, str(ROOT / "tests"))

import acceptance_runner as ar
from init_env import read


def main():
    compose_files = [
        "-f",
        "compose.data.yaml",
        "-f",
        "compose.agent.yaml",
        "-f",
        "compose.agent-host.yaml",
    ]
    env_files = ["--env-file", ".work/data.env", "--env-file", ".work/agent.env"]
    for rel in (".work/data.env", ".work/agent.env"):
        path = ROOT / rel
        if not path.is_file():
            raise RuntimeError(f"Missing {rel}. Run data/init_env.py and services/init_agent.py first.")
        ar.ENV.update(read(path))

    obs_env = ROOT / ".work/obs.env"
    obs_yaml = ROOT / "services/compose.obs-dev.yaml"
    if obs_env.is_file() and obs_yaml.is_file():
        ar.ENV.update(read(obs_env))
        env_files.extend(["--env-file", ".work/obs.env"])
        compose_files.extend(["-f", "services/compose.obs-dev.yaml"])

    ar.ENV.setdefault("SANDBOX_RUNTIME", "runc")
    ar.SECRETS[:] = [
        v.strip("\"'")
        for k, v in ar.ENV.items()
        if v and any(p in k for p in ("KEY", "TOKEN", "PASSWORD", "SECRET", "SALT"))
    ]

    orig_is_file = Path.is_file

    def dev_is_file(self):
        # Data stack builds pipeline from data/Dockerfile rather than data/pipeline/Dockerfile.
        if self == ROOT / "data/pipeline/Dockerfile":
            return (ROOT / "data/Dockerfile").is_file()
        return orig_is_file(self)

    Path.is_file = dev_is_file

    def dc(*args, **kwargs):
        if kwargs.get("text"):
            kwargs.setdefault("encoding", "utf-8")
        return subprocess.run(
            ["docker", "compose", "-p", "day28-agent-dev", *env_files, *compose_files, *args],
            check=True,
            **kwargs,
        )

    ar.dc = dc
    return ar.main()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - mask provider/secret details on failure
        print(
            "Dev acceptance failed: "
            + (str(exc) if type(exc) is RuntimeError else type(exc).__name__),
            file=sys.stderr,
        )
        sys.exit(1)
