"""service.py - glues pre-processing (documents), Stage 1 (classifier) and Stage 2 (rules) together."""
from __future__ import annotations

import base64
import binascii
import time

from . import attachment_analysis, documents, rules, settings
from .classifier import StatusClassifier
from .schemas import AssessIn, DepartmentIn

NOTES = [
    "Decision support for human verification, not an automatic closure decision.",
    "The deployed pair model predicts a department status and how relevant its remark is to the complaint.",
    "The 0-100 score is an estimate: expected status credit is weighted by the model's complaint-relevance probability "
    "and department role. It has not been calibrated against officer decisions.",
    "Model probabilities are estimates, not guarantees. A low complaint-relevance score is sent for human review.",
    "A 'Completed' remark may report a refusal or a bare claim, not a fix.",
    "Attachments: extracted text (including OCR) is compared with the complaint and used only when the remark is weak. "
    "Attachment-based results have not been independently validated and are sent for review.",
]


def _read_attachments(rec: DepartmentIn) -> tuple[list[dict], str]:
    """Extract text from every attachment of one department. Never raises: problems become per-file reports."""
    reports, texts = [], []
    for att in rec.attachments:
        rep = {"filename": att.filename, "method": None, "pages": 0, "scanned_pages": 0, "chars": 0,
               "truncated": False, "language": None, "warnings": [], "error": None}
        try:
            info = documents.extract_text(base64.b64decode(att.content_base64, validate=True), att.filename)
            rep.update({k: info[k] for k in ("method", "pages", "scanned_pages", "chars", "truncated", "language", "warnings")})
            if info["text"]:
                texts.append(info["text"])
        except (ValueError, binascii.Error) as exc:
            rep["error"] = "The content is not valid base64." if isinstance(exc, binascii.Error) else str(exc)
        reports.append(rep)
    if rec.attachment_text and rec.attachment_text.strip():
        texts.insert(0, documents.redact(rec.attachment_text.strip()))
    return reports, "\n".join(texts)[:settings.MAX_TEXT_CHARS]


def run_assessment(clf: StatusClassifier, body: AssessIn) -> dict:
    t0 = time.perf_counter()
    thr = settings.REVIEW_THRESHOLD
    use_att = settings.ATTACHMENT_MODE != "off"
    complaint_text = body.complaint_text.strip()

    prepared = []
    for r in body.records:
        reports, att_text = _read_attachments(r) if use_att else ([], "")
        provided = use_att and bool(r.attachments or (r.attachment_text and r.attachment_text.strip()))
        prepared.append({"department": r.department.strip(), "role": (r.role or "").strip() or None,
                         "remarks": r.remarks.strip(), "reports": reports, "att_text": att_text, "provided": provided,
                         "language": documents.detect_language(att_text) if att_text else None})

    idx = [i for i, p in enumerate(prepared) if p["remarks"]]
    remark_preds = dict(zip(
        idx, clf.classify([prepared[i]["remarks"] for i in idx], complaint_text=complaint_text or None)))

    depts = []
    for i, p in enumerate(prepared):
        flags = rules.remark_flags(p["remarks"])
        issue, analysis = None, None
        if p["provided"]:
            if not p["att_text"]:
                issue = "no readable text (" + ("; ".join(w for r in p["reports"] for w in r["warnings"] + ([r["error"]] if r["error"] else [])) or "empty file") + ")"
            elif not p["language"]["english_ok"]:
                issue = (f"the text is mostly {p['language']['script']}; the status model reads English only"
                         if p["language"]["script"] != "unknown" else "too little text to judge")
            else:
                analysis = attachment_analysis.analyze(clf, p["att_text"], thr, complaint_text=complaint_text or None)
                if analysis is not None and not analysis.get("relevant", True):
                    issue = "no document passages match the complaint closely enough"
                elif analysis is None:
                    issue = "too little text to judge"

        res = rules.resolve_status(remark_preds.get(i), analysis, flags["attachment_is_substance"], thr,
                                   getattr(clf, "relevance_threshold", None))
        used = res["source"] == "attachment"
        summary = None
        if p["provided"]:
            summary = {"files": p["reports"], "chars": len(p["att_text"]), "language": p["language"], "used": used,
                       "status": analysis["status"] if analysis else None,
                       "probability": round(analysis["probability"], 3) if analysis else None,
                       "relevance_probability": round(analysis["relevance_probability"], 3)
                       if analysis and analysis.get("relevance_probability") is not None else None,
                       "confident": analysis["confident"] if analysis else None,
                       "mixed": analysis["mixed"] if analysis else None,
                       "snippet": analysis["snippet"] if analysis else None,
                       "windows_considered": analysis["windows_considered"] if analysis else None, "issue": issue}
        depts.append({
            "department": p["department"], "role": p["role"], "remarks": p["remarks"],
            "status": res["status"], "probability": res["probability"], "probs": res["probs"],
            "relevance_probability": res.get("relevance_probability"),
            "status_source": res["source"], "conflict": res["conflict"], "bare_claim": flags["bare_claim"],
            "attachment_referenced": flags["attachment_referenced"],
            # a "report attached" remark is only a problem if the attachment did not rescue it
            "attachment_is_substance": flags["attachment_is_substance"] and not used,
            "attachment_issue": issue if p["provided"] else None,
            "attachment_mixed": bool(analysis and analysis["mixed"] and used),
            "attachment": summary})

    result = rules.assess(depts, thr, getattr(clf, "relevance_threshold", None))
    result.update({"complaint_text": complaint_text, "model_version": clf.version, "review_threshold": thr,
                   "relevance_threshold": getattr(clf, "relevance_threshold", None),
                   "attachment_mode": settings.ATTACHMENT_MODE, "notes": NOTES,
                   "elapsed_ms": round((time.perf_counter() - t0) * 1000)})
    return result


def run_classify(clf: StatusClassifier, texts: list[str], complaint_text: str = "") -> dict:
    t0 = time.perf_counter()
    preds = clf.classify(texts, complaint_text=complaint_text.strip() or None)
    for p in preds:
        p["needs_review"] = (p["probability"] < settings.REVIEW_THRESHOLD
                             or (p.get("relevance_probability") is not None
                                 and getattr(clf, "relevance_threshold", None) is not None
                                 and p["relevance_probability"] < clf.relevance_threshold))
    return {"results": preds, "threshold": settings.REVIEW_THRESHOLD,
            "relevance_threshold": getattr(clf, "relevance_threshold", None), "model_version": clf.version,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
