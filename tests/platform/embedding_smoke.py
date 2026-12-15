"""Exercise the local pooling server without opening a host port or calling a provider."""

import json
import math
import sys
import urllib.request
from pathlib import Path


def probe():
    for query in ["Ai được phê duyệt hạn mức tín dụng?", "data " * 250]:
        request = urllib.request.Request(
            "http://127.0.0.1:8000/v1/embeddings",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"model": "embed", "input": [query]}).encode(),
        )
        with urllib.request.urlopen(request, timeout=90) as response:
            payload = json.load(response)
        vec = payload["data"][0]["embedding"]
        count = payload["usage"]["prompt_tokens"]
        if len(vec) != 384 or not all(math.isfinite(v) for v in vec) or not any(vec):
            raise AssertionError("Invalid embedding")
        if len(query) > 128 and count <= 128:
            raise AssertionError("Long input was truncated")
        print(
            f"PASS input tokens={count}, embedding dimensions={len(vec)}, finite and nonzero"
        )


if __name__ == "__main__":
    if "--inside" in sys.argv:
        probe()
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra"))
        from orchestrate import dc

        dc(
            "exec",
            "-T",
            "vllm-embedding",
            "python",
            "-",
            "--inside",
            input=Path(__file__).read_bytes(),
        )
