"""
Download the three pretrained models once, into models/hub/, so the server can run offline.

    pip install huggingface_hub
    python scripts/download_models.py

Needs internet access to huggingface.co for this one step. Afterwards copy models/hub/ to the
offline machine. evidence_models.py uses these local copies automatically.
Approx. size: all-MiniLM-L6-v2 90 MB, paraphrase-multilingual-MiniLM-L12-v2 470 MB,
nli-deberta-v3-base 740 MB.
"""
from pathlib import Path

from huggingface_hub import snapshot_download

IDS = [
    "sentence-transformers/all-MiniLM-L6-v2",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    "cross-encoder/nli-deberta-v3-base",
]
hub = Path(__file__).resolve().parent.parent / "models" / "hub"
for model_id in IDS:
    target = hub / model_id.split("/")[-1]
    print("Downloading", model_id, "->", target)
    snapshot_download(repo_id=model_id, local_dir=str(target))
print("Done.")