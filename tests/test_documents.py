import io
from pathlib import Path

import pytest

from app import documents as D
from app import settings

DEMO = Path(__file__).resolve().parent.parent / "data" / "demo_attachments"
needs_ocr = pytest.mark.skipif(not D.capabilities()["ocr"], reason="Tesseract not installed")


def read(name):
    return (DEMO / name).read_bytes()


def test_text_pdf_needs_no_ocr():
    r = D.extract_text(read("action_report_text.pdf"), "a.pdf")
    assert r["method"] == "pdf_text" and r["scanned_pages"] == 0 and "desilted" in r["text"].lower()
    assert "\r" not in r["text"] and r["language"]["english_ok"]


@needs_ocr
def test_scanned_pdf_is_ocrd():
    r = D.extract_text(read("action_report_scanned.pdf"), "scan.pdf")
    assert r["method"] == "ocr" and r["scanned_pages"] == 1
    assert "sanction" in r["text"].lower() and "progress" in r["text"].lower()


@needs_ocr
def test_image_is_ocrd():
    r = D.extract_text(read("referral_letter.png"), "letter.png")
    assert r["method"] == "ocr" and "forwarded" in r["text"].lower()


@needs_ocr
def test_mixed_pdf_text_page_plus_scanned_page(tmp_path):
    from PIL import Image
    from reportlab.pdfgen import canvas
    import pypdfium2 as pdfium
    c = canvas.Canvas(str(tmp_path / "t.pdf")); c.drawString(50, 800, "The sewer line was desilted and the work is completed on site today."); c.save()
    a = pdfium.PdfDocument(str(tmp_path / "t.pdf")); b = pdfium.PdfDocument(DEMO / "action_report_scanned.pdf"); a.import_pages(b)
    buf = io.BytesIO(); a.save(buf)
    r = D.extract_text(buf.getvalue(), "mixed.pdf")
    assert r["method"] == "pdf_text+ocr" and r["pages"] == 2 and r["scanned_pages"] == 1
    assert "desilted" in r["text"].lower() and "sanction" in r["text"].lower()


def test_scanned_pdf_without_ocr_warns_instead_of_failing(monkeypatch):
    monkeypatch.setattr(D, "_tesseract", lambda: None)
    r = D.extract_text(read("action_report_scanned.pdf"), "scan.pdf")
    assert r["text"] == "" and any("OCR" in w for w in r["warnings"])


def test_docx_and_txt(tmp_path):
    import docx
    d = docx.Document(); d.add_paragraph("The work has been completed."); t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Item", "Done"
    buf = io.BytesIO(); d.save(buf)
    r = D.extract_text(buf.getvalue(), "r.docx")
    assert r["method"] == "docx" and "completed" in r["text"] and "Item | Done" in r["text"]
    assert D.extract_text(b"Plain note about the drain.", "n.txt")["method"] == "txt"


def test_personal_numbers_are_masked():
    r = D.extract_text(b"Call 9876543210 or mail a.b@gov.in. Aadhaar 1234 5678 9012. Ref 123456789012.", "n.txt")
    assert "9876543210" not in r["text"] and "a.b@gov.in" not in r["text"] and "1234 5678 9012" not in r["text"]
    assert "[PHONE]" in r["text"] and "[EMAIL]" in r["text"]
    assert "9876543210" in D.extract_text(b"Call 9876543210 now please.", "n.txt", redact_pii=False)["text"]


@pytest.mark.parametrize("data,name", [(b"", "a.pdf"), (b"MZ\x90\x00 not a doc", "a.exe"), (b"\x89PNG\r\n\x1a\njunk", "a.png")])
def test_unusable_input_raises(data, name):
    with pytest.raises(ValueError):
        D.extract_text(data, name)


def test_too_large(monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 100)
    with pytest.raises(ValueError, match="larger"):
        D.extract_text(b"x" * 101, "a.txt")


def test_damaged_pdf_gives_warning_not_crash():
    r = D.extract_text(b"%PDF-1.4 this is not really a pdf", "a.pdf")
    assert r["text"] == "" and r["warnings"]


def test_language_detection():
    assert D.detect_language("The work has been completed and the line is clear now.")["english_ok"]
    hindi = D.detect_language("सीवर लाइन की सफाई कर दी गई है और काम पूरा हो गया है")
    assert hindi["script"] == "devanagari" and not hindi["english_ok"]
    assert D.detect_language("ਸੀਵਰ ਲਾਈਨ ਦੀ ਸਫਾਈ ਕਰ ਦਿੱਤੀ ਗਈ ਹੈ ਅਤੇ ਕੰਮ ਪੂਰਾ ਹੋ ਗਿਆ ਹੈ")["script"] == "gurmukhi"
    assert D.detect_language("ok")["script"] == "unknown"
