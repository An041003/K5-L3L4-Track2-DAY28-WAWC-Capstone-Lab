import math
import os

import httpx


def embeddings(texts):
    response = httpx.post(os.environ["LITELLM_URL"]+"/v1/embeddings",
                          headers={"Authorization": "Bearer "+os.environ["EMBED_API_KEY"]},
                          json={"model": "embed", "input": texts}, timeout=90)
    response.raise_for_status()
    data = sorted(response.json()["data"], key=lambda item: item["index"])
    vectors = [item["embedding"] for item in data]
    if [item["index"] for item in data] != list(range(len(texts))) or any(
        len(v) != 384 or not all(math.isfinite(x) for x in v) for v in vectors
    ):
        raise ValueError("embed must return one finite 384-dimensional vector per input")
    return vectors


def qdrant(method, path, body=None):
    response = httpx.request(method, os.environ["QDRANT_URL"]+path, json=body,
                             headers={"api-key": os.environ["QDRANT_API_KEY"]}, timeout=45)
    response.raise_for_status()
    return response.json()["result"]


def document_filter(role, **fields):
    allowed = {"viewer": ["viewer"], "research": ["viewer"], "analyst": ["viewer", "analyst"],
               "admin": ["viewer", "analyst", "admin"]}[role]
    must = [{"key": "min_role", "match": {"any": allowed}}]
    must.extend({"key": k, "match": {"value": v}} for k, v in fields.items() if v is not None)
    return {"must": must}
