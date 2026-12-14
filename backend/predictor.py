"""
predictor.py - the one interface other code should call.

    predictor = GrievancePredictor()
    result = predictor.predict(complaint_text, departmental_action_records)

Stage 1: a fine-tuned classifier labels each department's remark with a status.
Stage 2: combine.assess() turns department statuses into the overall assessment.
Optional: evidence_models.EvidenceModels adds relevance / coverage / NLI signals (use_signals=True).

Attachments: a remark that refers to an attached document is flagged. If the caller supplies
`attachment_text` (from POST /extract) it is shown to the optional signal models, but it is NOT
used for the status, because the classifier has not been trained on documents.

Runs on CPU. Loads the model once; reuse the same GrievancePredictor object.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from attachments import references_attachment
from combine import STATUSES, assess, is_bare_claim
from evidence_models import (EvidenceModels, LOW_COVERAGE, LOW_RELEVANCE,
                             NLI_STRONG_RESOLVED, NLI_WEAK_RESOLVED)

DEFAULT_MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "dept_classifier"


def _get(record: dict, *keys: str, default=None):
    """First non-empty value among several accepted key names."""
    for k in keys:
        v = record.get(k)
        if v is not None and str(v).strip() != "":
            return v
    return default


class GrievancePredictor:
    def __init__(self, model_dir: str | Path = DEFAULT_MODEL_DIR, max_length: int = 128,
                 batch_size: int = 16, evidence: EvidenceModels | None = None):
        model_dir = Path(model_dir)
        if not model_dir.exists():
            raise FileNotFoundError(
                f"Model folder not found: {model_dir}. Unzip dept_classifier.zip into models/."
            )
        self.max_length = max_length
        self.batch_size = batch_size
        self.tokenizer = AutoTokenizer.from_pretrained(str(model_dir))
        self.model = AutoModelForSequenceClassification.from_pretrained(str(model_dir))
        self.model.eval()
        self.labels = self._load_labels(model_dir)
        self.model_version = self._load_version(model_dir)
        self.evidence = evidence
        self.signals_default = os.getenv("SAMADHAN_SIGNALS") == "1"

    # ------------------------------------------------------------------ loading
    def _load_labels(self, model_dir: Path) -> list[str]:
        labels_file = model_dir / "labels.json"
        if labels_file.exists():
            labels = json.loads(labels_file.read_text(encoding="utf-8"))
        else:
            id2label = self.model.config.id2label
            labels = [id2label[i] for i in sorted(id2label)]
        if set(labels) != set(STATUSES):
            raise ValueError(
                f"Model labels {labels} do not match expected statuses {STATUSES}. Check labels.json."
            )
        return labels

    @staticmethod
    def _load_version(model_dir: Path) -> str:
        meta = model_dir / "metadata.json"
        if meta.exists():
            return str(json.loads(meta.read_text(encoding="utf-8")).get("model_version", "unknown"))
        return "unknown"

    # ----------------------------------------------------------------- stage 1
    def classify(self, texts: list[str]) -> list[tuple[str, float]]:
        """Return (status, probability) for each remark text."""
        out: list[tuple[str, float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i:i + self.batch_size]
            enc = self.tokenizer(batch, truncation=True, max_length=self.max_length,
                                 padding=True, return_tensors="pt")
            with torch.no_grad():
                probs = torch.softmax(self.model(**enc).logits, dim=-1)
            for p in probs:
                idx = int(p.argmax())
                out.append((self.labels[idx], float(p[idx])))
        return out

    # ------------------------------------------------------------ optional signals
    @staticmethod
    def _signal_warnings(dept_results: list[dict], signals: dict) -> list[str]:
        warns = []
        for dr, s in zip(dept_results, signals["departments"]):
            name = dr["department"]
            if s["relevance"] is not None and s["relevance"] < LOW_RELEVANCE:
                warns.append(f"{name}: the remark may not address this complaint (relevance {s['relevance']:.2f}).")
            nli = s.get("nli")
            if nli:
                resolved = nli["resolved"]["entail"]
                if dr["status"] == "Completed" and resolved < NLI_WEAK_RESOLVED:
                    warns.append(f"{name}: classified Completed, but the remark gives weak support for 'resolved'.")
                if dr["status"] in ("Pending", "Not Done") and resolved >= NLI_STRONG_RESOLVED:
                    warns.append(f"{name}: classified {dr['status']}, but the remark reads like a resolution.")
        cov = signals["coverage"]
        if cov["issues_total"] > 1 and cov["score"] < LOW_COVERAGE:
            sample = "; ".join(f'"{u[:90]}"' for u in cov["uncovered"][:2])
            warns.append(f"Some points in the complaint may not be addressed, e.g. {sample}.")
        return warns

    # ----------------------------------------------------------------- public
    def predict(self, complaint_text: str, departmental_action_records: list[dict],
                use_signals: bool | None = None) -> dict[str, Any]:
        """
        complaint_text: the citizen's original complaint (required).
        departmental_action_records: one dict per department action:
            {"department": "...", "role": "Lead" | "Supporting", "remarks": "...",
             "attachment_text": "..."   # optional, from POST /extract
            }
        Also accepted: "action_department", "department_role", "action_taken_remarks".
        use_signals: run the optional three-model signal layer (slower; models must be installed).
        """
        if not isinstance(complaint_text, str) or not complaint_text.strip():
            raise ValueError("complaint_text must be a non-empty string")
        if not departmental_action_records:
            raise ValueError("departmental_action_records must contain at least one record")

        records = []
        for i, rec in enumerate(departmental_action_records, start=1):
            if not isinstance(rec, dict):
                raise ValueError(f"Record {i} must be a dict")
            records.append({
                "department": str(_get(rec, "department", "action_department", default=f"Department {i}")),
                "role": _get(rec, "role", "department_role"),
                "remarks": str(_get(rec, "remarks", "action_taken_remarks", default="")).strip(),
                "attachment_text": str(_get(rec, "attachment_text", default="")).strip(),
            })

        # Classify only non-empty remarks; empty ones are treated as Pending.
        to_classify = [(i, r["remarks"]) for i, r in enumerate(records) if r["remarks"]]
        predicted = dict(zip([i for i, _ in to_classify],
                             self.classify([t for _, t in to_classify])))

        dept_results = []
        for i, r in enumerate(records):
            if i in predicted:
                status, prob = predicted[i]
                empty = False
            else:
                status, prob, empty = "Pending", 0.5, True
            dept_results.append({
                "department": r["department"], "role": r["role"],
                "status": status, "probability": prob, "remarks_empty": empty,
                "attachment_referenced": references_attachment(r["remarks"]),
                "attachment_read": bool(r["attachment_text"]),
                "bare_claim": is_bare_claim(r["remarks"]),
            })

        result = assess(dept_results)

        want_signals = self.signals_default if use_signals is None else use_signals
        signals = None
        if want_signals:
            try:
                if self.evidence is None:
                    self.evidence = EvidenceModels()
                signals = self.evidence.signals(complaint_text, records)
                extra = self._signal_warnings(dept_results, signals)
                result["warnings"].extend(extra)
                if extra:
                    result["needs_review"] = True
            except Exception as exc:    # models not installed / not downloaded
                result["warnings"].append(f"Extra signals are unavailable ({type(exc).__name__}).")
        result["signals"] = signals

        notes = ["Decision support for human verification, not an automatic closure decision.",
                 "Score weights and confidence are uncalibrated assumptions.",
                 "Status classifier was trained on synthetic data only."]
        notes.append("Extra signals use pretrained models that are not trained on this task; thresholds are assumptions."
                     if signals else
                     "The complaint text is not used unless extra signals are enabled.")
        if any(d["attachment_read"] for d in dept_results):
            notes.append("Attachment text is not used for the status yet; the classifier has not been trained on documents.")
        result["model_version"] = self.model_version
        result["notes"] = notes
        return result


if __name__ == "__main__":
    demo_records = [
        {"department": "Public Health Wing", "role": "Lead",
         "remarks": "Super-sucker machine desilted the sewer line and the flow was tested."},
        {"department": "Engineering Wing", "role": "Supporting",
         "remarks": "JE inspected the downstream pipe. Estimate sent for sanction."},
    ]
    p = GrievancePredictor()
    print(json.dumps(p.predict("Sewage is overflowing near the market.", demo_records), indent=2))