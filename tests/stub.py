"""Keyword-based stand-in classifier: deterministic, so tests can check the pipeline logic around the model."""
LABELS = ["Completed", "In Progress", "Referred", "Unclear"]


class StubClassifier:
    version, base_model, labels, max_len, sessions = "stub", "stub", LABELS, 256, [1]

    def info(self):
        return {"version": "stub", "base_model": "stub", "ensemble_size": 1, "labels": LABELS, "max_len": 256}

    def classify(self, texts, complaint_text=None):
        out = []
        for t in texts:
            low = t.lower()
            if "forwarded" in low or "referred" in low:
                s, p = "Referred", 0.93
            elif "completed" in low or "desilted" in low or "work is done" in low:
                s, p = "Completed", 0.96
            elif "progress" in low or "sanction" in low:
                s, p = "In Progress", 0.92
            elif "attached" in low or "resolved" in low:
                s, p = "Unclear", 0.90
            else:
                s, p = "Unclear", 0.60
            out.append({"status": s, "probability": p,
                        "probs": {k: (p if k == s else round((1 - p) / 3, 4)) for k in LABELS},
                        "relevance_probability": 0.99 if complaint_text else None})
        return out
