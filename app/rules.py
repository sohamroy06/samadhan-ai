"""
rules.py - Stage 2. No ML here.

  resolve_status()  one department: remark and/or attachment evidence -> one status
  assess()          all departments -> overall category, score, warnings, review flag

All numbers (credits, role weights, factors) are STARTING ASSUMPTIONS, not validated.
Calibrate them against officer-reviewed cases before relying on the score.
"""
from __future__ import annotations

import re
from typing import Any

from . import settings

PENDING = "Pending"   # set by rule when a department gave no remarks and no usable attachment; never predicted

CREDIT = {            # resolution credit per department status, 0-100 (In Progress also covers partial completion)
    "Completed": 100, "In Progress": 25, "Referred": 10, "Pending": 10, "Unclear": 15,
}
ROLE_WEIGHT = {"lead": 1.5, "supporting": 1.0}
UNCLEAR_CONFIDENCE_FACTOR = 0.7     # overall confidence is reduced when any department is unclear
SHORT_ATTACHMENT_WORDS = 12         # a remark this short that points to an attachment says nothing by itself

PHRASE = {
    "Completed": "reports the work as completed",
    "In Progress": "has started action; work is not yet complete or only partly done",
    "Referred": "passed the matter to another office; no action recorded here",
    "Pending": "no remarks recorded; matter is awaiting a step",
    "Unclear": "remarks do not say what was actually done",
}

# ---------------------------------------------------------------- remark flags
_ATTACH_RE = re.compile(
    r"\b(attach(?:ed|ment|ments)?|enclos(?:ed|ure|ures)|annexure|annexed|herewith|please find|"
    r"find enclosed|appended)\b", re.I)
_NEGATED_RE = re.compile(r"\b(no|not|without|nil)\b[^.]{0,25}\b(attach\w*|enclos\w*)\b", re.I)
_BARE_RE = re.compile(
    r"^\W*(?:the\s+|this\s+)?(?:complaint|grievance|matter|issue|problem|case|reference)\s+"
    r"(?:has\s+been\s+|is\s+|stands\s+|was\s+)?(?:already\s+)?"
    r"(?:resolved|redressed|disposed(?:\s+of)?|attended|closed|settled|dealt(?:\s+with)?)\W*$"
    r"|^\W*(?:necessary\s+)?action\s+(?:has\s+been\s+)?taken\W*$|^\W*(?:resolved|done|disposed)\W*$", re.I)


def references_attachment(text: str) -> bool:
    return bool(text) and not _NEGATED_RE.search(text) and bool(_ATTACH_RE.search(text))


def is_bare_claim(text: str) -> bool:
    """Generic one-line completion claim that gives nothing to verify ('Complaint resolved.')."""
    t = (text or "").strip()
    return len(t.split()) <= 6 and bool(_BARE_RE.match(t))


def remark_flags(text: str) -> dict:
    ref = references_attachment(text)
    return {"attachment_referenced": ref,
            "attachment_is_substance": ref and len(text.split()) <= SHORT_ATTACHMENT_WORDS,
            "bare_claim": is_bare_claim(text)}


# ------------------------------------------------------------ one department
def resolve_status(remark: dict | None, attach: dict | None, remark_is_substance: bool = False,
                   threshold: float | None = None, relevance_threshold: float | None = None) -> dict:
    """
    remark: {status, probability, probs, relevance_probability?} or None (no remark text)
    attach: analysis dict from attachment_analysis.analyze() or None (no usable attachment)
    remark_is_substance: the remark is only a pointer such as 'Report is attached.'
    Returns the selected status/relevance, source and conflict flag. source: remark | attachment | none
    """
    thr = settings.REVIEW_THRESHOLD if threshold is None else threshold
    att_ok = bool(attach and attach.get("confident"))

    if remark is None:
        if att_ok:
            return {"status": attach["status"], "probability": attach["probability"], "probs": attach["probs"],
                    "relevance_probability": attach.get("relevance_probability"),
                    "source": "attachment", "conflict": False}
        if attach is not None:      # a document was supplied but says nothing usable
            return {"status": "Unclear", "probability": attach["probability"], "probs": None,
                    "relevance_probability": attach.get("relevance_probability"),
                    "source": "attachment", "conflict": False}
        return {"status": PENDING, "probability": 0.5, "probs": None, "relevance_probability": None,
                "source": "none", "conflict": False}

    relevance = remark.get("relevance_probability")
    unrelated = (relevance is not None and relevance_threshold is not None
                 and relevance < relevance_threshold)
    weak = remark["status"] == "Unclear" or remark["probability"] < thr or remark_is_substance or unrelated
    if att_ok and weak:
        return {"status": attach["status"], "probability": attach["probability"], "probs": attach["probs"],
                "relevance_probability": attach.get("relevance_probability"),
                "source": "attachment", "conflict": False}
    conflict = (att_ok and not weak and attach["status"] != remark["status"])
    return {"status": remark["status"], "probability": remark["probability"], "probs": remark.get("probs"),
            "relevance_probability": remark.get("relevance_probability"),
            "source": "remark", "conflict": bool(conflict)}


# --------------------------------------------------------------------- overall
def derive_category(statuses: list[str]) -> str:
    if not statuses:
        raise ValueError("At least one department status is required")
    if all(s == "Completed" for s in statuses):
        return "Fully Resolved"
    if any(s == "Completed" for s in statuses):
        return "Partially Resolved"          # real progress, but something remains
    if any(s == "In Progress" for s in statuses):
        return "Action Initiated"
    if any(s == "Unclear" for s in statuses):
        return "Inconclusive"
    return "Pending"                          # only Referred / Pending left


def _w(role: str | None) -> float:
    return ROLE_WEIGHT.get((role or "").strip().lower(), 1.0)


def resolution_score(depts: list[dict]) -> int:
    """Expected status credit per department, relevance-adjusted, then weighted by department role."""
    total = sum(_w(d.get("role")) for d in depts)
    def expected_credit(dept: dict) -> float:
        probs = dept.get("probs")
        if probs:
            mass = sum(max(float(probs.get(status, 0.0)), 0.0) for status in CREDIT)
            credit = (sum(CREDIT[status] * max(float(probs.get(status, 0.0)), 0.0)
                          for status in CREDIT) / mass if mass else CREDIT[dept["status"]])
        else:
            credit = CREDIT[dept["status"]]
        relevance = dept.get("relevance_probability")
        if relevance is not None:
            credit *= min(max(float(relevance), 0.0), 1.0)
        return credit

    return int(round(sum(expected_credit(d) * _w(d.get("role")) for d in depts) / total))


def overall_confidence(depts: list[dict]) -> float:
    """Confidence in the CATEGORY: the weakest department that has evidence, reduced if any is unclear."""
    scored = [min(d["probability"], d["relevance_probability"])
              if d.get("relevance_probability") is not None else d["probability"]
              for d in depts if d.get("status_source", "remark") != "none"]
    conf = min(scored) if scored else 0.0
    if any(d["status"] == "Unclear" for d in depts):
        conf *= UNCLEAR_CONFIDENCE_FACTOR
    return round(conf, 3)


def _names(depts, *statuses):
    return [d["department"] for d in depts if d["status"] in statuses]


def build_evidence(depts: list[dict], category: str) -> list[str]:
    ev = []
    for d in depts:
        role = f" ({d['role']})" if d.get("role") else ""
        src = " [from attachment]" if d.get("status_source") == "attachment" else ""
        ev.append(f"{d['department']}{role}: {PHRASE[d['status']]}{src}")
    referred = _names(depts, "Referred")
    if referred:
        ev.append(f"{', '.join(referred)} passed the matter to another office; progress now depends on that office.")
    done = _names(depts, "Completed")
    open_ = [d for d in depts if d["status"] != "Completed"]
    if category == "Fully Resolved":
        ev.append(f"All {len(depts)} department(s) report completion. Verify on the ground before closing.")
    elif category == "Partially Resolved":
        remaining = ", ".join(f"{d['department']} ({d['status']})" for d in open_)
        ev.append(f"Completion reported by {', '.join(done)} does not resolve the whole grievance. Still open: {remaining}.")
    elif category == "Action Initiated":
        ev.append("Action has started but no department reports the problem fixed.")
    elif category == "Pending":
        ev.append("No department has recorded any action of its own yet.")
    elif category == "Inconclusive":
        ev.append("The remarks do not contain enough information to judge the outcome.")
    return ev


def assess(depts: list[dict[str, Any]], threshold: float | None = None,
           relevance_threshold: float | None = None) -> dict[str, Any]:
    """
    depts: [{department, role, remarks, status, probability, probs, relevance_probability?, status_source, conflict, bare_claim,
             attachment_referenced, attachment_is_substance, attachment_issue, attachment_mixed, attachment}]
    Missing keys are treated as "not applicable", so remark-only callers need not set the attachment ones.
    """
    thr = settings.REVIEW_THRESHOLD if threshold is None else threshold
    for d in depts:
        if d["status"] not in CREDIT:
            raise ValueError(f"Unknown department status: {d['status']!r}")
        d.setdefault("status_source", "remark")
    category = derive_category([d["status"] for d in depts])
    confidence = overall_confidence(depts)

    names = lambda pred: [d["department"] for d in depts if pred(d)]       # noqa: E731
    no_evidence = names(lambda d: d["status_source"] == "none")
    from_att = names(lambda d: d["status_source"] == "attachment")
    low = names(lambda d: d["status_source"] != "none" and d["probability"] < thr)
    low_relevance = names(lambda d: d["status_source"] != "none"
                          and d.get("relevance_probability") is not None
                          and relevance_threshold is not None
                          and d["relevance_probability"] < relevance_threshold)
    conflict = names(lambda d: d.get("conflict"))
    bare = names(lambda d: d.get("bare_claim") and d["status"] == "Completed" and d["status_source"] == "remark")
    ptr = names(lambda d: d.get("attachment_is_substance"))
    mixed = names(lambda d: d.get("attachment_mixed"))
    issues = [(d["department"], d["attachment_issue"]) for d in depts if d.get("attachment_issue")]
    missing_att = names(lambda d: d.get("attachment_referenced") and not d.get("attachment"))

    warnings = []
    if len(depts) == 1:
        warnings.append("Only one department recorded. This cannot show whether other parts of the complaint "
                        "need another department.")
    if any(d["status"] == "Unclear" for d in depts):
        warnings.append("At least one department remark is unclear.")
    if low:
        warnings.append(f"Low-certainty prediction for: {', '.join(low)}.")
    if low_relevance:
        warnings.append(f"Remarks or documents may not address the complaint for: {', '.join(low_relevance)}. "
                        "The relevance-adjusted score is reduced; verify the match.")
    if no_evidence:
        warnings.append(f"No remarks or usable attachment for: {', '.join(no_evidence)}. Treated as Pending.")
    if from_att:
        warnings.append(f"Status taken from the attachment, not the remark, for: {', '.join(from_att)}. "
                        "Reading documents has not been validated on NIC files yet.")
    if conflict:
        warnings.append(f"Remark and attachment disagree for: {', '.join(conflict)}.")
    if mixed:
        warnings.append(f"The attachment sends mixed signals for: {', '.join(mixed)}.")
    for name, issue in issues:
        warnings.append(f"Attachment for {name} could not be used: {issue}.")
    if missing_att:
        warnings.append(f"Remarks refer to an attachment that was not supplied: {', '.join(missing_att)}.")
    if bare:
        warnings.append(f"Completion is claimed without any detail: {', '.join(bare)}. Verify before relying on it.")

    needs_review = (category == "Inconclusive" or confidence < thr or bool(no_evidence) or bool(bare) or bool(ptr)
                    or bool(conflict) or bool(mixed) or bool(issues) or bool(low_relevance)
                    or (settings.ATTACHMENT_REVIEW and bool(from_att)))
    return {
        "resolution_score": None if category == "Inconclusive" else resolution_score(depts),
        "resolution_category": category,
        "confidence": confidence,
        "needs_review": needs_review,
        "evidence": build_evidence(depts, category),
        "warnings": warnings,
        "department_results": [{
            "department": d["department"], "role": d.get("role"), "status": d["status"],
            "status_source": d["status_source"], "probability": round(d["probability"], 3), "probs": d.get("probs"),
            "relevance_probability": (round(d["relevance_probability"], 3)
                                      if d.get("relevance_probability") is not None else None),
            "remarks": d.get("remarks", ""), "remarks_empty": not d.get("remarks"),
            "low_certainty": d["status_source"] != "none" and d["probability"] < thr,
            "attachment_referenced": bool(d.get("attachment_referenced")),
            "bare_claim": bool(d.get("bare_claim")), "conflict": bool(d.get("conflict")),
            "attachment": d.get("attachment"),
        } for d in depts],
    }
