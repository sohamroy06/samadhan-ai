"""End-to-end through run_assessment with the keyword stub classifier and REAL document extraction/OCR."""
import base64
from pathlib import Path

import pytest

from app import documents, settings
from app.schemas import AssessIn
from app.service import run_assessment
from stub import StubClassifier

DEMO = Path(__file__).resolve().parent.parent / "data" / "demo_attachments"
needs_ocr = pytest.mark.skipif(not documents.capabilities()["ocr"], reason="Tesseract not installed")
clf = StubClassifier()


def att(name):
    return {"filename": name, "content_base64": base64.b64encode((DEMO / name).read_bytes()).decode()}


def run(*records):
    return run_assessment(clf, AssessIn(records=list(records)))


def dept(r, i=0):
    return r["department_results"][i]


@needs_ocr
def test_pointer_remark_is_rescued_by_scanned_attachment():
    r = run({"department": "Roads", "remarks": "Report is attached.", "attachments": [att("action_report_scanned.pdf")]})
    d = dept(r)
    assert d["status"] == "In Progress" and d["status_source"] == "attachment"
    assert d["attachment"]["used"] and d["attachment"]["files"][0]["method"] == "ocr" and d["attachment"]["snippet"]
    assert r["needs_review"] and any("attachment" in w for w in r["warnings"])      # unvalidated -> human checks


@needs_ocr
def test_attachment_only_no_remark():
    r = run({"department": "Enforcement", "attachments": [att("referral_letter.png")]})
    assert dept(r)["status"] == "Referred" and dept(r)["status_source"] == "attachment"


def test_consistent_attachment_changes_nothing_and_needs_no_review():
    r = run({"department": "PH", "remarks": "The sewer line was desilted and the work is completed.",
             "attachments": [att("action_report_text.pdf")]})
    d = dept(r)
    assert d["status_source"] == "remark" and not d["conflict"] and d["attachment"]["status"] == "Completed"
    assert not d["attachment"]["used"] and not r["needs_review"]


@needs_ocr
def test_remark_and_attachment_disagree_is_flagged_and_remark_kept():
    r = run({"department": "PH", "remarks": "The sewer line was desilted and the work is completed.",
             "attachments": [att("referral_letter.png")]})
    d = dept(r)
    assert d["status"] == "Completed" and d["status_source"] == "remark" and d["conflict"]
    assert r["needs_review"] and any("disagree" in w for w in r["warnings"])


def test_text_pdf_alone_gives_status():
    r = run({"department": "PH", "attachments": [att("action_report_text.pdf")]})
    assert dept(r)["status"] == "Completed" and dept(r)["status_source"] == "attachment"


def test_unreadable_attachment_is_reported_not_crashed():
    bad = {"filename": "x.pdf", "content_base64": base64.b64encode(b"%PDF-1.4 broken").decode()}
    r = run({"department": "PH", "remarks": "Report is attached.", "attachments": [bad]})
    d = dept(r)
    assert d["attachment"]["issue"] and d["attachment"]["files"][0]["warnings"] and r["needs_review"]
    assert d["status_source"] == "remark"


def test_invalid_base64_is_a_file_error_not_a_500():
    r = run({"department": "PH", "remarks": "The work is done and completed.", "attachments": [{"filename": "a.pdf", "content_base64": "###"}]})
    assert dept(r)["attachment"]["files"][0]["error"] and r["needs_review"]


def test_unsupported_file_type_is_a_file_error():
    r = run({"department": "PH", "remarks": "The work is done and completed.",
             "attachments": [{"filename": "a.exe", "content_base64": base64.b64encode(b"MZ junk").decode()}]})
    assert "Unsupported" in dept(r)["attachment"]["files"][0]["error"]


def test_hindi_text_is_not_fed_to_the_english_model():
    hindi = "सीवर लाइन की सफाई कर दी गई है और काम पूरा हो गया है। शिकायत का निस्तारण कर दिया गया है।"
    r = run({"department": "PH", "remarks": "The work is done and completed.", "attachment_text": hindi})
    d = dept(r)
    assert d["attachment"]["issue"] and "devanagari" in d["attachment"]["issue"] and d["attachment"]["status"] is None
    assert d["status_source"] == "remark" and r["needs_review"]


def test_precomputed_attachment_text_path_and_redaction():
    r = run({"department": "PH", "remarks": "Report is attached.",
             "attachment_text": "The sewer line was desilted and the work is completed. Contact 9876543210 for details."})
    d = dept(r)
    assert d["status"] == "Completed" and d["status_source"] == "attachment"
    assert "9876543210" not in str(d["attachment"])


def test_mode_off_ignores_attachments(monkeypatch):
    monkeypatch.setattr(settings, "ATTACHMENT_MODE", "off")
    r = run({"department": "PH", "remarks": "Report is attached.", "attachments": [att("action_report_text.pdf")]})
    d = dept(r)
    assert d["attachment"] is None and d["status_source"] == "remark" and r["needs_review"]    # pointer remark, nothing read


def test_review_flag_for_attachment_can_be_relaxed(monkeypatch):
    monkeypatch.setattr(settings, "ATTACHMENT_REVIEW", False)
    r = run({"department": "PH", "attachments": [att("action_report_text.pdf")]})
    assert dept(r)["status_source"] == "attachment" and not r["needs_review"]


def test_remark_only_flow_unchanged():
    r = run({"department": "A", "role": "Lead", "remarks": "The sewer line was desilted and the work is completed."},
            {"department": "B", "role": "Supporting", "remarks": ""})
    assert dept(r, 1)["status"] == "Pending" and dept(r, 1)["status_source"] == "none" and r["needs_review"]
    assert r["resolution_category"] == "Partially Resolved"


def test_assessment_pairs_remarks_with_complaint_and_returns_relevance():
    class PairStub(StubClassifier):
        relevance_threshold = 0.29

        def classify(self, texts, complaint_text=None):
            self.seen_complaint = complaint_text
            predictions = super().classify(texts, complaint_text)
            for prediction in predictions:
                prediction["relevance_probability"] = 0.42
            return predictions

    pair_clf = PairStub()
    result = run_assessment(pair_clf, AssessIn(
        complaint_text="A blocked sewer is overflowing.",
        records=[{"department": "Public Health", "remarks": "The sewer was cleaned and tested."}],
    ))

    assert pair_clf.seen_complaint == "A blocked sewer is overflowing."
    assert dept(result)["relevance_probability"] == 0.42
    assert result["relevance_threshold"] == 0.29
