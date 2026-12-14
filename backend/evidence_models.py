"""
evidence_models.py - optional "extra signals" from three PRETRAINED models.

  sentence-transformers/all-MiniLM-L6-v2                       English embeddings
  sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2  Hindi / Hinglish / mixed embeddings
  cross-encoder/nli-deberta-v3-base                            natural-language inference (English)

What each is for (none is trained on grievances):
  relevance  - cosine similarity of complaint vs remark. Says whether a remark is ABOUT the
               complaint. It does NOT say the complaint was resolved.
  coverage   - share of the complaint's sentences that some department remark is close to.
  NLI        - zero-shot: does the remark entail "the problem has been fixed", "work started",
               "nothing done yet", "request refused"? Used to cross-check the status classifier.

These signals are reported next to the assessment and raise warnings when they disagree with
the classifier. They do NOT change the category or score. All thresholds are assumptions to be
tuned on human-labelled real data.

Models load lazily on first use. For offline use, run scripts/download_models.py once and the
copies in models/hub/ are used automatically (or set SAMADHAN_MODELS_DIR).
STATUS: logic tested with stand-ins only; the real models have not been run here.
"""

from __future__ import annotations

import os
import re
from importlib.util import find_spec
from pathlib import Path
from typing import Any

MODEL_IDS = {
    "english_embed": "sentence-transformers/all-MiniLM-L6-v2",
    "multi_embed": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    "nli": "cross-encoder/nli-deberta-v3-base",
}
HYPOTHESES = {
    "resolved": "The problem has been fixed and the work is complete.",
    "in_progress": "Work on the problem has started but is not finished.",
    "pending": "Nothing has been done yet and the matter is waiting.",
    "refused": "The request has been refused or cannot be done.",
}
LOW_RELEVANCE = 0.25        # cosine below this: remark may not be about the complaint
COVER_THRESHOLD = 0.35      # an issue counts as covered if some remark is at least this close
LOW_COVERAGE = 0.50
NLI_WEAK_RESOLVED = 0.30    # "Completed" but NLI entailment of "resolved" below this
NLI_STRONG_RESOLVED = 0.70  # "Pending/Not Done" but NLI entailment of "resolved" above this
MAX_ISSUES = 8
MAX_EVIDENCE_CHARS = 1500

_HINDI_ROMAN = {"hai", "hain", "nahi", "nahin", "nhi", "kripya", "mera", "meri", "mere", "hum", "aap",
                "mein", "aur", "bhi", "kiya", "karne", "raha", "rahi", "rahe", "hua", "hui", "liye",
                "wala", "wali", "pani", "sadak", "shikayat", "samasya", "abhi", "bahut", "kuch",
                "koi", "apna", "apni", "jaldi", "dhanyavad", "kya"}


def is_non_english(text: str) -> bool:
    """Devanagari/Gurmukhi script, or Latin text with two or more romanised Hindi words."""
    if re.search(r"[\u0900-\u097F\u0A00-\u0A7F]", text):
        return True
    words = re.findall(r"[a-z]+", text.lower())
    return sum(w in _HINDI_ROMAN for w in words) >= 2


def split_issues(complaint: str) -> list[str]:
    parts = re.split(r"(?<=[.;?!])\s+|\n+", complaint.strip())
    issues = [p.strip() for p in parts if len(p.split()) >= 4]
    return (issues or [complaint.strip()])[:MAX_ISSUES]


class EvidenceModels:
    def __init__(self, models_dir: str | Path | None = None):
        default = Path(__file__).resolve().parent.parent / "models" / "hub"
        self.models_dir = Path(models_dir or os.getenv("SAMADHAN_MODELS_DIR") or default)
        self._embed: dict[str, Any] = {}
        self._nli: tuple | None = None

    # ------------------------------------------------------------- loading
    def _path(self, key: str) -> str:
        local = self.models_dir / MODEL_IDS[key].split("/")[-1]
        return str(local) if local.exists() else MODEL_IDS[key]

    def _embedder(self, key: str):
        if key not in self._embed:
            from sentence_transformers import SentenceTransformer
            self._embed[key] = SentenceTransformer(self._path(key), device="cpu")
        return self._embed[key]

    def _nli_model(self):
        if self._nli is None:
            from transformers import AutoModelForSequenceClassification, AutoTokenizer
            path = self._path("nli")
            tok = AutoTokenizer.from_pretrained(path)
            model = AutoModelForSequenceClassification.from_pretrained(path).eval()
            id2label = {int(k): str(v).lower() for k, v in model.config.id2label.items()}
            ent = next((i for i, l in id2label.items() if "entail" in l), 1)    # fallback: documented order
            con = next((i for i, l in id2label.items() if "contradict" in l), 0)
            self._nli = (tok, model, ent, con)
        return self._nli

    def available(self) -> dict:
        return {"sentence_transformers": bool(find_spec("sentence_transformers")),
                "transformers": bool(find_spec("transformers")),
                "models_dir": str(self.models_dir),
                "local_copies": [k for k in MODEL_IDS if (self.models_dir / MODEL_IDS[k].split("/")[-1]).exists()]}

    # ------------------------------------------------------------ scoring
    @staticmethod
    def _embed_key(*texts: str) -> str:
        return "multi_embed" if any(is_non_english(t) for t in texts if t) else "english_embed"

    def _cosines(self, key: str, anchor: str, others: list[str]) -> list[float]:
        vecs = self._embedder(key).encode([anchor] + others, normalize_embeddings=True, convert_to_numpy=True)
        return [max(0.0, float(vecs[0] @ v)) for v in vecs[1:]]

    def _nli_probs(self, premise: str) -> dict[str, dict[str, float]]:
        import torch
        tok, model, ent, con = self._nli_model()
        names = list(HYPOTHESES)
        enc = tok([premise] * len(names), [HYPOTHESES[n] for n in names], truncation="only_first",
                  max_length=512, padding=True, return_tensors="pt")
        with torch.no_grad():
            probs = torch.softmax(model(**enc).logits, dim=-1)
        return {n: {"entail": round(float(probs[i][ent]), 3), "contradict": round(float(probs[i][con]), 3)}
                for i, n in enumerate(names)}

    def signals(self, complaint: str, records: list[dict]) -> dict[str, Any]:
        """records: [{department, remarks, attachment_text?}] -> signals dict."""
        used: set[str] = set()
        texts = []
        for r in records:
            t = (r.get("remarks") or "").strip()
            att = (r.get("attachment_text") or "").strip()
            texts.append((t + " " + att[:MAX_EVIDENCE_CHARS]).strip()[:MAX_EVIDENCE_CHARS])

        depts = []
        for r, text in zip(records, texts):
            if not text:
                depts.append({"department": r["department"], "relevance": None, "relevance_model": None, "nli": None})
                continue
            key = self._embed_key(complaint, text)
            used.add(MODEL_IDS[key])
            rel = self._cosines(key, complaint, [text])[0]
            used.add(MODEL_IDS["nli"])
            depts.append({"department": r["department"], "relevance": round(rel, 3),
                          "relevance_model": key, "nli": self._nli_probs(text)})

        issues = split_issues(complaint)
        non_empty = [t for t in texts if t]
        uncovered: list[str] = []
        if non_empty:
            key = self._embed_key(complaint, *non_empty)
            used.add(MODEL_IDS[key])
            for issue in issues:
                best = max(self._cosines(key, issue, non_empty))
                if best < COVER_THRESHOLD:
                    uncovered.append(issue[:140])
        else:
            uncovered = [i[:140] for i in issues]
        coverage = 1 - len(uncovered) / len(issues)
        return {"models_used": sorted(used),
                "coverage": {"score": round(coverage, 3), "issues_total": len(issues), "uncovered": uncovered},
                "departments": depts}