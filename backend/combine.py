"""
combine.py - rule layer. No ML here.

Takes department-level results (status + probability per department) and produces the
overall grievance assessment: category, score, confidence, evidence, warnings.

All numbers below (credits, role weights, penalties, thresholds) are STARTING ASSUMPTIONS.
They are not validated. Calibrate them against human-reviewed cases before trusting them.
"""

from __future__ import annotations

import re
from typing import Any

# Department-level statuses. Must match the labels the classifier was trained on.
STATUSES = [
    "Completed", "Partially Completed", "In Progress", "Pending", "Not Done", "Unclear",
]

# How much "resolution credit" each department status earns (0-100).
CREDIT = {
    "Completed": 100,
    "Partially Completed": 50,
    "In Progress": 25,
    "Pending": 10,
    "Not Done": 0,
    "Unclear": 15,
}

# Lead department counts a bit more in the score. Unknown roles count as 1.0.
ROLE_WEIGHT = {"lead": 1.5, "supporting": 1.0}
DEFAULT_ROLE_WEIGHT = 1.0

UNCLEAR_CONFIDENCE_FACTOR = 0.7     # confidence is reduced when any remark is unclear
LOW_PROB_THRESHOLD = 0.60           # a department prediction below this is flagged
REVIEW_CONFIDENCE_THRESHOLD = 0.60  # overall confidence below this -> needs human review

PHRASE = {
    "Completed": "reports the work as completed",
    "Partially Completed": "reports partial completion; some work remains",
    "In Progress": "has started action; work is not yet complete",
    "Pending": "no action recorded yet; matter is awaiting a step",
    "Not Done": "no meaningful action; the problem appears to remain",
    "Unclear": "remarks do not say what was actually done",
}


# A remark that only claims completion in generic words ("Complaint resolved") cannot be verified.
_BARE_CLAIM_RE = re.compile(
    r"^\W*(?:the\s+|this\s+)?(?:complaint|grievance|matter|issue|problem|case|reference)\s+"
    r"(?:has\s+been\s+|is\s+|stands\s+|was\s+)?(?:already\s+)?"
    r"(?:resolved|redressed|disposed(?:\s+of)?|attended|closed|settled|dealt(?:\s+with)?)\W*$"
    r"|^\W*(?:necessary\s+)?action\s+(?:has\s+been\s+)?taken\W*$|^\W*(?:resolved|done|disposed)\W*$",
    re.I,
)


def is_bare_claim(remarks: str) -> bool:
    """True for generic one-line completion claims that give no detail to verify."""
    text = (remarks or "").strip()
    return len(text.split()) <= 6 and bool(_BARE_CLAIM_RE.match(text))


def derive_category(statuses: list[str]) -> str:
    """Overall category from department statuses. Same rule the training data used."""
    if not statuses:
        raise ValueError("At least one department status is required")
    if all(s == "Completed" for s in statuses):
        return "Fully Resolved"
    if any(s in ("Completed", "Partially Completed") for s in statuses):
        return "Partially Resolved"     # real progress, but something remains
    if any(s == "In Progress" for s in statuses):
        return "Action Initiated"
    if any(s == "Not Done" for s in statuses):
        return "Not Resolved"
    if any(s == "Unclear" for s in statuses):
        return "Inconclusive"
    return "Pending"


def _role_weight(role: str | None) -> float:
    return ROLE_WEIGHT.get((role or "").strip().lower(), DEFAULT_ROLE_WEIGHT)


def resolution_score(dept_results: list[dict[str, Any]]) -> int:
    """Weighted average of department credits, 0-100."""
    total = sum(_role_weight(d.get("role")) for d in dept_results)
    value = sum(CREDIT[d["status"]] * _role_weight(d.get("role")) for d in dept_results)
    return int(round(value / total))


def overall_confidence(dept_results: list[dict[str, Any]]) -> float:
    """
    Confidence in the CATEGORY, separate from the score.
    Starts from the weakest department prediction (the category is only as reliable as
    its least certain department) and is reduced if any remark is unclear.
    NOT calibrated: 0.9 does not mean 90% of such predictions are correct.
    """
    conf = min(d["probability"] for d in dept_results)
    if any(d["status"] == "Unclear" for d in dept_results):
        conf *= UNCLEAR_CONFIDENCE_FACTOR
    return round(conf, 3)


def _names(dept_results: list[dict[str, Any]], *statuses: str) -> list[str]:
    return [d["department"] for d in dept_results if d["status"] in statuses]


def build_evidence(dept_results: list[dict[str, Any]], category: str) -> list[str]:
    evidence = []
    for d in dept_results:
        role = f" ({d['role']})" if d.get("role") else ""
        evidence.append(f"{d['department']}{role}: {PHRASE[d['status']]}")

    done = _names(dept_results, "Completed")
    not_done = [d for d in dept_results if d["status"] != "Completed"]
    n = len(dept_results)

    if category == "Fully Resolved":
        evidence.append(f"All {n} department(s) report completion. Verify on the ground before closing.")
    elif category == "Partially Resolved":
        remaining = ", ".join(f"{d['department']} ({d['status']})" for d in not_done)
        if done:
            evidence.append(
                f"Completion reported by {', '.join(done)} does not resolve the grievance. "
                f"Still open: {remaining}."
            )
        else:
            evidence.append(f"Partial progress only. Still open: {remaining}.")
    elif category == "Action Initiated":
        evidence.append("Action has started but no department reports the problem fixed.")
    elif category == "Pending":
        evidence.append("No department has recorded any action yet.")
    elif category == "Not Resolved":
        evidence.append("No department reports a fix, and at least one reports no meaningful action.")
    elif category == "Inconclusive":
        evidence.append("The remarks do not contain enough information to judge the outcome.")
    return evidence


def assess(dept_results: list[dict[str, Any]]) -> dict[str, Any]:
    """
    dept_results: list of dicts with keys
        department, role, status, probability  (+ optional remarks_empty: bool)
    Returns the overall assessment (without model_version; the predictor adds that).
    """
    for d in dept_results:
        if d["status"] not in CREDIT:
            raise ValueError(f"Unknown department status: {d['status']!r}")

    statuses = [d["status"] for d in dept_results]
    category = derive_category(statuses)
    confidence = overall_confidence(dept_results)

    warnings = []
    if len(dept_results) == 1:
        warnings.append(
            "Only one department recorded. This cannot show whether other parts of the "
            "complaint need another department."
        )
    if any(d["status"] == "Unclear" for d in dept_results):
        warnings.append("At least one department remark is unclear.")
    low = [d["department"] for d in dept_results if d["probability"] < LOW_PROB_THRESHOLD]
    if low:
        warnings.append(f"Low-certainty prediction for: {', '.join(low)}.")
    empty = [d["department"] for d in dept_results if d.get("remarks_empty")]
    if empty:
        warnings.append(f"No remarks recorded for: {', '.join(empty)}. Treated as Pending.")

    unread = [d["department"] for d in dept_results
              if d.get("attachment_referenced") and not d.get("attachment_read")]
    if unread:
        warnings.append(f"Remarks refer to an attachment that was not read: {', '.join(unread)}.")
    bare = [d["department"] for d in dept_results if d.get("bare_claim") and d["status"] == "Completed"]
    if bare:
        warnings.append(f"Completion is claimed without any detail: {', '.join(bare)}. Verify before relying on it.")

    needs_review = (
        category == "Inconclusive"
        or confidence < REVIEW_CONFIDENCE_THRESHOLD
        or bool(empty)
        or bool(unread)
        or bool(bare)
    )

    return {
        # A score is not meaningful when the remarks cannot be understood.
        "resolution_score": None if category == "Inconclusive" else resolution_score(dept_results),
        "resolution_category": category,
        "confidence": confidence,
        "needs_review": needs_review,
        "evidence": build_evidence(dept_results, category),
        "warnings": warnings,
        "department_results": [
            {
                "department": d["department"],
                "role": d.get("role"),
                "status": d["status"],
                "probability": round(d["probability"], 3),
                "attachment_referenced": bool(d.get("attachment_referenced")),
                "attachment_read": bool(d.get("attachment_read")),
                "bare_claim": bool(d.get("bare_claim")),
            }
            for d in dept_results
        ],
    }