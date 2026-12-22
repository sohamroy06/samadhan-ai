"""
attachment_analysis.py - compare extracted document passages with the complaint and infer ONE status.

The model's exported input limits are smaller than many documents. So a document is cut into short windows, the
windows most likely to describe an action are picked, each window is compared with the complaint, and the results
are combined:

  * only relevant, confident (>= threshold), non-Unclear windows count
  * the most confident one decides the status; its first words are returned as the evidence snippet
  * if confident windows disagree (e.g. one Completed, one In Progress) the result is marked "mixed"
  * no confident window -> Unclear

This is a heuristic. It has NOT been validated on real NIC documents. Measure it with scripts/eval_attachments.py.
"""
from __future__ import annotations

import re

WINDOW_CHARS = 600
MIN_WINDOW_CHARS = 40
MAX_WINDOWS = 8

_ACTION = re.compile(
    r"\b(done|complet\w*|resolv\w*|rectif\w*|repair\w*|replac\w*|clear\w*|clean\w*|desilt\w*|remov\w*|restor\w*|install\w*|"
    r"inspect\w*|visit\w*|found|issu\w*|sent|forward\w*|refer\w*|submit\w*|action|work|start\w*|initiat\w*|sanction\w*|"
    r"estimate|approv\w*|pending|await\w*|inform\w*|dispos\w*|notice|tested|closed|jurisdiction|competent)\b", re.I)


def split_windows(text: str) -> list[str]:
    """Pack sentences into windows of at most WINDOW_CHARS characters."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]
    windows, cur = [], ""
    for s in sentences:
        if cur and len(cur) + len(s) + 1 > WINDOW_CHARS:
            windows.append(cur); cur = s
        else:
            cur = f"{cur} {s}".strip()
        while len(cur) > WINDOW_CHARS * 1.5:                     # one enormous run-on line
            windows.append(cur[:WINDOW_CHARS]); cur = cur[WINDOW_CHARS:]
    if cur:
        windows.append(cur)
    return [w for w in windows if len(w) >= MIN_WINDOW_CHARS]


def pick_windows(windows: list[str], k: int = MAX_WINDOWS) -> list[str]:
    """The k windows with the most action words (ties: later in the document first), kept in document order."""
    ranked = sorted(range(len(windows)), key=lambda i: (len(_ACTION.findall(windows[i])), i), reverse=True)[:k]
    return [windows[i] for i in sorted(ranked)]


def _key_sentence(window: str) -> str:
    """The sentence with the most action words (ties: the later one): the clearest evidence for a reader."""
    sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", window) if x.strip()] or [window]
    return max(reversed(sents), key=lambda x: len(_ACTION.findall(x)))[:200]


def analyze(clf, text: str, threshold: float, complaint_text: str | None = None) -> dict | None:
    windows = split_windows(text)
    if not windows:
        return None
    chosen = pick_windows(windows)
    preds = clf.classify(chosen, complaint_text=complaint_text)
    relevance_threshold = getattr(clf, "relevance_threshold", None)
    relevant = [(p, w) for p, w in zip(preds, chosen)
                if (not complaint_text or p.get("relevance_probability") is None
                    or relevance_threshold is None or p["relevance_probability"] >= relevance_threshold)]
    confident = [(p, w) for p, w in relevant
                 if p["status"] != "Unclear" and p["probability"] >= threshold]
    if confident:
        best, win = max(confident, key=lambda pw: pw[0]["probability"])
        return {"status": best["status"], "probability": best["probability"], "probs": best["probs"], "confident": True,
                "relevance_probability": best.get("relevance_probability"), "relevant": True,
                "mixed": len({p["status"] for p, _ in confident}) > 1, "windows_total": len(windows),
                "windows_considered": len(chosen), "snippet": _key_sentence(win)}
    if not relevant:
        best, win = max(zip(preds, chosen), key=lambda pw: pw[0].get("relevance_probability") or 0.0)
        return {"status": "Unclear", "probability": best["probability"], "probs": best["probs"], "confident": False,
                "relevance_probability": best.get("relevance_probability"), "relevant": False,
                "mixed": False, "windows_total": len(windows), "windows_considered": len(chosen),
                "snippet": _key_sentence(win)}
    unclear = max(p["probs"].get("Unclear", 0.0) for p in preds)
    return {"status": "Unclear", "probability": float(unclear), "probs": None, "confident": False, "mixed": False,
            "relevance_probability": max((p.get("relevance_probability") or 0.0 for p, _ in relevant), default=None),
            "relevant": True,
            "windows_total": len(windows), "windows_considered": len(chosen), "snippet": None}
