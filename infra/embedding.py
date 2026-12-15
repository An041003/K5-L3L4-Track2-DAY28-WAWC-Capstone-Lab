"""Download only the files needed by the offline pooling server."""

import hashlib
import json
import shutil
from pathlib import Path
from urllib.request import urlopen

BASE = (
    "https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
)
REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
WEIGHTS = "model.safetensors"
SHA256 = "eaa086f0ffee582aeb45b36e34cdd1fe2d6de2bef61f8a559a1bbc9bd955917b"
FILES = [
    "config.json",
    "1_Pooling/config.json",
    "config_sentence_transformers.json",
    "modules.json",
    "sentence_bert_config.json",
    "sentencepiece.bpe.model",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "unigram.json",
    WEIGHTS,
]


def valid(path, name):
    if not path.is_file():
        return False
    if name == WEIGHTS:
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == SHA256
    if name.endswith(".json"):
        try:
            obj = json.loads(path.read_bytes())
            return bool(obj) and (
                name != "config.json"
                or (
                    obj.get("hidden_size") == 384
                    and obj.get("max_position_embeddings", 0) >= 512
                )
            )
        except ValueError:
            return False
    return path.stat().st_size == 5069051


def models():
    folder = Path(__file__).resolve().parents[1] / "models/embedding"
    for name in FILES:
        target = folder / name
        if valid(target, name):
            continue
        if target.exists():
            raise RuntimeError(
                f"Invalid existing model file {name}. Check model revision before replacing it."
            )
        print(f"Downloading {name}", flush=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".part")
        with (
            urlopen(f"{BASE}/resolve/{REVISION}/{name}", timeout=120) as src,
            tmp.open("wb") as dst,
        ):
            shutil.copyfileobj(src, dst)
        if not valid(tmp, name):
            raise RuntimeError(f"Invalid model file {name}")
        tmp.replace(target)
    print("Embedding ready (384 dimensions, weights SHA256 verified).")
