import hashlib
import json
import os
import uuid
from pathlib import Path

import pyarrow as pa

from vector_api import embeddings, qdrant
from transforms import ContractViolation, validated

DOC_FIELDS = ("id", "title", "category", "min_role", "content")
DOC_SCHEMA = pa.schema([(field, pa.string()) for field in DOC_FIELDS])
CATEGORIES = ("credit", "order", "data", "ops", "privacy", "agent", "vendor")


def docs_bronze(lake):
    raw = Path(os.environ["DOCUMENTS_FILE"]).read_bytes()
    revision = hashlib.sha256(raw).hexdigest()
    version = lake.version("bronze/documents")
    appended = version < 0 or latest_snapshot(lake)["revision"] != revision
    if appended:
        row = dict(revision=revision, raw=raw.decode("utf-8"), sequence=version+1)
        lake.write("bronze/documents", pa.Table.from_pylist([row]), mode="append")
    return dict(changed=lake.get("state/docs-finished.json") != lake.version("bronze/documents"), rows=int(appended))


def latest_snapshot(lake):
    rows = lake.read("bronze/documents")
    return max(rows.to_pylist(), key=lambda row: row["sequence"])


def docs_silver(lake):
    snapshot = latest_snapshot(lake)
    if lake.get("state/docs-silver.json") == snapshot["revision"]:
        return dict(changed=False, rows=0)
    try:
        docs = json.loads(snapshot["raw"])
        if not isinstance(docs, list) or any(not isinstance(d, dict) for d in docs):
            raise ValueError("expected an array of documents")
        rows = [{f: d.get(f) if isinstance(d.get(f), str) else None for f in DOC_FIELDS} for d in docs]
    except ValueError as error:
        lake.put(f"quarantine/documents/{snapshot['revision']}.json", {"error": str(error)})
        lake.put("state/docs-finished.json", lake.version("bronze/documents"))
        raise ContractViolation({"documents_format": 1}) from error
    lake.write("silver/documents", pa.Table.from_pylist(rows, schema=DOC_SCHEMA))
    lake.put("state/docs-silver.json", snapshot["revision"])
    return dict(changed=True, rows=len(rows))


def docs_embed(lake):
    version = validated(lake, "documents", ["documents"])["documents"]
    revision = lake.get("state/docs-silver.json")
    if latest_snapshot(lake)["revision"] != revision:
        raise ContractViolation({"documents_pending": 1})
    docs = lake.read("silver/documents", version).to_pylist()
    # Build a full snapshot before switching the docs alias. Removed documents disappear at the switch.
    target = "day28_docs_"+revision
    aliases = qdrant("GET", "/aliases")["aliases"]
    current = next((a["collection_name"] for a in aliases if a["alias_name"] == "docs"), None)
    if current != target:
        if not qdrant("GET", f"/collections/{target}/exists")["exists"]:
            qdrant("PUT", f"/collections/{target}", {"vectors": {"size": 384, "distance": "Cosine"}})
        for field in ("doc_id", "category", "min_role"):
            qdrant("PUT", f"/collections/{target}/index?wait=true", {"field_name": field, "field_schema": "keyword"})
        for start in range(0, len(docs), 16):
            batch = docs[start:start+16]
            vecs = embeddings([f"{d['title']}\n{d['content']}" for d in batch])
            points = [dict(id=str(uuid.uuid5(uuid.NAMESPACE_URL, d["id"])), vector=v,
                           payload={**d, "doc_id": d["id"]}) for d, v in zip(batch, vecs, strict=True)]
            qdrant("PUT", f"/collections/{target}/points?wait=true", {"points": points})
        actions = [{"delete_alias": {"alias_name": "docs"}}] if current else []
        actions.append({"create_alias": {"alias_name": "docs", "collection_name": target}})
        qdrant("POST", "/collections/aliases", {"actions": actions})
    for item in qdrant("GET", "/collections")["collections"]:
        if item["name"].startswith("day28_docs_") and item["name"] != target:
            qdrant("DELETE", "/collections/"+item["name"])
    lake.put("state/docs-finished.json", lake.version("bronze/documents"))
    return dict(changed=current != target, rows=len(docs))
