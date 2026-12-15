"""CPU-only MiniLM endpoint for the Windows lab when TEI is unavailable."""

import os

import torch
import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel, Field
from transformers import AutoModel, AutoTokenizer

torch.set_num_threads(3)
tokenizer = AutoTokenizer.from_pretrained(".work/minilm", local_files_only=True)
model = AutoModel.from_pretrained(".work/minilm", local_files_only=True).eval()
app = FastAPI()


class Batch(BaseModel):
    input: list[str] = Field(min_length=1, max_length=16)


@app.post("/v1/embeddings")
def embed(body: Batch):
    inputs = tokenizer(
        body.input, padding=True, truncation=True, max_length=128, return_tensors="pt"
    )
    with torch.no_grad():
        hidden = model(**inputs).last_hidden_state
        mask = inputs["attention_mask"].unsqueeze(-1)
        mean = (hidden * mask).sum(dim=1) / mask.sum(dim=1)
        vectors = torch.nn.functional.normalize(mean, dim=-1)
    count = int(mask.sum())
    return {
        "object": "list",
        "model": "embed",
        "data": [
            {"index": i, "embedding": vector, "object": "embedding"}
            for i, vector in enumerate(vectors.tolist())
        ],
        "usage": {"prompt_tokens": count, "total_tokens": count},
    }


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("EMBED_PORT", "28109")))
