"""Run real probes through the internal API. No runner port is published."""

import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name, flush=True)
    if not ok:
        raise AssertionError(name)


def probes():
    import docker

    def call(path, body=None, token=True, expected=200):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + os.environ["SANDBOX_TOKEN"]
        req = urllib.request.Request(
            "http://127.0.0.1:8000" + path,
            headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            with urllib.request.urlopen(req, timeout=35) as response:
                if expected != response.status:
                    raise AssertionError(path + " unexpected success")
                return json.load(response)
        except HTTPError as exc:
            if exc.code != expected:
                raise
            return True

    def run(code):
        return call("/run", {"code": code})

    check("anonymous probe rejected", call("/probe", token=False, expected=401))
    check("anonymous run rejected", call("/run", {"code": "pass"}, False, 401))
    check(
        "caller options rejected",
        call("/run", {"code": "pass", "image": "other"}, expected=422),
    )
    check("empty code rejected", call("/run", {"code": ""}, expected=422))
    check("oversized code rejected", call("/run", {"code": "x" * 8001}, expected=422))
    probe = call("/probe")
    result = run("print(sum(range(1,101)))")
    check(
        "math", result["exit_code"] == 0 and int(result["stdout"]) == sum(range(1, 101))
    )
    check(
        "runtime " + result["runtime"],
        result["runtime"] == probe["runtime"] == os.environ["SANDBOX_RUNTIME"],
    )
    check("nonroot", run("import os;print(os.getuid())")["stdout"].strip() == "65534")
    check(
        "read-only root",
        "Read-only file system" in run("open('/blocked.txt','w')")["stderr"],
    )
    check(
        "no external interface",
        run("import socket;print([n for i,n in socket.if_nameindex() if n!='lo'])")[
            "stdout"
        ].strip()
        == "[]",
    )
    net = run("import socket;socket.create_connection(('192.0.2.1',443),timeout=2)")
    check(
        "network unavailable",
        net["exit_code"] != 0 and "unreachable" in net["stderr"].lower(),
    )
    out = run("import sys;print('x'*6000);print('y'*3000,file=sys.stderr)")
    check("output capped", len(out["stdout"]) == 4000 and len(out["stderr"]) == 2000)
    client = docker.from_env()

    def children():
        return {
            c.id: c
            for c in client.containers.list(
                all=True, filters={"label": "vin-day28.sandbox=true"}
            )
        }

    before = set(children())
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(run, "import time;time.sleep(30)")
        for _ in range(40):
            current = children()
            ids = set(current) - before
            if ids:
                break
            time.sleep(0.15)
        check("one temporary container", len(ids) == 1)
        child = current[ids.pop()]
        child.reload()
        config = child.attrs["HostConfig"]
        check(
            "isolation flags",
            config["ReadonlyRootfs"]
            and config["NetworkMode"] == "none"
            and "ALL" in config["CapDrop"]
            and any("no-new-privileges" in x for x in config["SecurityOpt"])
            and "noexec" in config["Tmpfs"]["/tmp"]
            and not config["Privileged"]
            and not config["Binds"],
        )
        check(
            "resource limits",
            0 < config["Memory"] == config["MemorySwap"] <= 128 * 2**20
            and 0 < config["PidsLimit"] <= 32
            and 0 < config["NanoCpus"] <= 500_000_000,
        )
        result = job.result()
        check(
            "timeout",
            result["timed_out"]
            and result["exit_code"] != 0
            and 9 <= result["seconds"] < 25,
        )
    check("cleanup", not (set(children()) - before))
    client.close()


if __name__ == "__main__":
    if "--inside" in sys.argv:
        probes()
    else:
        root = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(root / "infra"))
        from orchestrate import dc

        dc(
            "exec",
            "-T",
            "sandbox-runner",
            "python",
            "-",
            "--inside",
            input=Path(__file__).read_bytes(),
        )
