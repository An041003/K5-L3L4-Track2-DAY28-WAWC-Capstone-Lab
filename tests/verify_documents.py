"""Exercise Qdrant snapshot switching using the mounted lab document file."""

import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "infra"))
from orchestrate import req, read, ROOT

env = read(ROOT / ".env")
auth = {"Authorization": "Bearer " + env["PIPELINE_TOKEN"]}
qauth = {"api-key": env["QDRANT_API_KEY"]}
path = ROOT / ".work/data/documents.json"
original = path.read_bytes()


def step(name):
    return req(
        "http://127.0.0.1:28116/steps/" + name,
        "POST",
        {"airflow_run_id": "docs-verify-" + uuid.uuid4().hex},
        auth,
    )


def publish():
    for name in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"):
        step(name)


def count():
    return req("http://127.0.0.1:28107/collections/docs", headers=qauth)["result"][
        "points_count"
    ]


publish()
baseline = count()
aliases = req("http://127.0.0.1:28107/aliases", headers=qauth)["result"]["aliases"]
old = next(a["collection_name"] for a in aliases if a["alias_name"] == "docs")
docs = json.loads(original)
extra = {
    **docs[0],
    "id": "DOC-INTEGRATION-" + str(uuid.uuid4().int),
    "title": "Kiểm tra chuyển alias",
    "content": "Chính sách kiểm tra snapshot tài liệu.",
}
try:
    path.write_text(json.dumps(docs + [extra], ensure_ascii=False), encoding="utf8")
    publish()
    assert count() == baseline + 1
    path.write_bytes(original)
    publish()
    assert count() == baseline
    assert not step("docs_bronze")["changed"]
    collections = req("http://127.0.0.1:28107/collections", headers=qauth)["result"][
        "collections"
    ]
    assert {c["name"] for c in collections if c["name"].startswith("day28_docs_")} == {
        old
    }
    print(
        f"PASS docs add/delete/replay {baseline} -> {baseline + 1} -> {baseline}; alias restored, obsolete snapshots removed"
    )
finally:
    path.write_bytes(original)
