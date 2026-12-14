"""
attachments.py - (1) detect remarks that point to an attached document,
                 (2) extract text from an uploaded document, best effort.

Everything here degrades gracefully: if an optional library is missing, extract_text()
returns what it can plus a warning. It never logs or stores document content.

Optional packages (see requirements.txt):
    pypdf or pdfplumber        text PDFs
    pytesseract + Pillow       scanned PDFs / images (also needs the Tesseract program,
                               with the Hindi language data "hin" for Hindi documents)
    pypdfium2                  renders PDF pages to images for OCR
    python-docx                .docx files

STATUS: written and unit-tested for the text paths only. OCR and real NIC documents are untested.
"""

from __future__ import annotations

import io
import re
import shutil
from importlib.util import find_spec

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_CHARS = 20_000
MIN_CHARS_PER_PAGE = 40          # fewer characters than this: page treated as scanned
OCR_LANGS = "hin+eng"

_ATTACH_RE = re.compile(
    r"\b(attach(?:ed|ment|ments)?|enclos(?:ed|ure|ures)|annexure|annexed|herewith|please find|"
    r"find enclosed|appended|reply (?:is |has been )?(?:submitted|enclosed))\b", re.I)
_NEGATED_RE = re.compile(r"\b(no|not|without|nil)\b[^.]{0,25}\b(attach\w*|enclos\w*)\b", re.I)
_SHORT_COPY_RE = re.compile(r"^\W*(?:a\s+)?cop(?:y|ies)\b", re.I)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(?:\+?91[-\s]?)?[6-9]\d{9}(?!\d)")
_AADHAAR = re.compile(r"(?<!\d)\d{4}\s\d{4}\s\d{4}(?!\d)")
_LONGNUM = re.compile(r"(?<!\d)\d{9,}(?!\d)")


def references_attachment(remarks: str) -> bool:
    """True if a department remark points to an attached/enclosed document."""
    if not remarks:
        return False
    if _NEGATED_RE.search(remarks):
        return False
    if _ATTACH_RE.search(remarks):
        return True
    return bool(_SHORT_COPY_RE.match(remarks)) and len(remarks.split()) <= 6


def capabilities() -> dict:
    ocr_text = bool(find_spec("pytesseract") and find_spec("PIL") and shutil.which("tesseract"))
    return {
        "pdf_text_library": "pdfplumber" if find_spec("pdfplumber") else ("pypdf" if find_spec("pypdf") else None),
        "ocr_ready": ocr_text,
        "pdf_page_rendering_for_ocr": bool(find_spec("pypdfium2")),
        "docx": bool(find_spec("docx")),
        "max_upload_mb": MAX_BYTES // (1024 * 1024),
    }


def redact(text: str) -> str:
    text = _EMAIL.sub("[EMAIL]", text)
    text = _AADHAAR.sub("[ID_NUMBER]", text)
    text = _PHONE.sub("[PHONE]", text)
    return _LONGNUM.sub("[NUMBER]", text)


# ------------------------------------------------------------------ PDF helpers
def _pdf_pages(data: bytes, warnings: list[str]) -> tuple[list[str], int]:
    try:
        if find_spec("pdfplumber"):
            import pdfplumber
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                total = len(pdf.pages)
                return [(p.extract_text() or "") for p in pdf.pages[:MAX_PAGES]], total
        if find_spec("pypdf"):
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted and not reader.decrypt(""):
                warnings.append("The PDF is password-protected and could not be opened.")
                return [], 0
            total = len(reader.pages)
            return [(p.extract_text() or "") for p in reader.pages[:MAX_PAGES]], total
    except Exception as exc:  # corrupt files, odd encodings
        warnings.append(f"The PDF could not be parsed ({type(exc).__name__}).")
        return [], 0
    warnings.append("No PDF text library installed (pip install pypdf).")
    return [], 0


def _ocr_image(img, warnings: list[str]) -> str:
    import pytesseract
    try:
        return pytesseract.image_to_string(img, lang=OCR_LANGS)
    except pytesseract.TesseractError:
        msg = "Hindi OCR data not installed; English-only OCR was used."
        if msg not in warnings:
            warnings.append(msg)
        return pytesseract.image_to_string(img, lang="eng")


def _ocr_pdf_pages(data: bytes, idxs: list[int], warnings: list[str]) -> dict[int, str]:
    if not find_spec("pypdfium2"):
        warnings.append("pypdfium2 is not installed, so scanned pages cannot be rendered for OCR.")
        return {}
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        return {i: _ocr_image(pdf[i].render(scale=2).to_pil(), warnings) for i in idxs}
    except Exception as exc:
        warnings.append(f"OCR failed ({type(exc).__name__}).")
        return {}


# -------------------------------------------------------------------- main API
def extract_text(data: bytes, filename: str = "", redact_pii: bool = True) -> dict:
    """
    Returns {text, method, pages, scanned_pages, chars, truncated, warnings}.
    Raises ValueError only for unusable input (empty, too large, unsupported type).
    """
    if not data:
        raise ValueError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise ValueError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")

    warnings: list[str] = []
    name = (filename or "").lower()
    pages = scanned = 0
    method, text = "none", "" 
    ocr_ok = capabilities()["ocr_ready"]

    if data[:5] == b"%PDF-":
        page_texts, total = _pdf_pages(data, warnings)
        pages = total
        if total > MAX_PAGES:
            warnings.append(f"Only the first {MAX_PAGES} of {total} pages were read.")
        scan_idx = [i for i, t in enumerate(page_texts) if len(t.strip()) < MIN_CHARS_PER_PAGE]
        scanned = len(scan_idx)
        method = "pdf_text" if page_texts else "none"
        if scan_idx:
            if ocr_ok:
                for i, t in _ocr_pdf_pages(data, scan_idx, warnings).items():
                    page_texts[i] = t
                method = "ocr" if scanned == len(page_texts) else "pdf_text+ocr"
            else:
                warnings.append(f"{scanned} page(s) look scanned and OCR is not available, so they were not read.")
        text = "\n".join(page_texts)
    elif data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff":
        pages = 1
        if ocr_ok:
            from PIL import Image
            text, method = _ocr_image(Image.open(io.BytesIO(data)), warnings), "ocr"
        else:
            warnings.append("OCR is not available, so the image was not read.")
    elif data[:2] == b"PK" and name.endswith(".docx"):
        if find_spec("docx"):
            import docx
            text = "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
            method = "docx"
        else:
            warnings.append("python-docx is not installed (pip install python-docx).")
    elif name.endswith(".txt"):
        text, method = data.decode("utf-8", errors="replace"), "txt"
    else:
        raise ValueError("Unsupported file type. Use PDF, PNG/JPEG, DOCX or TXT.")

    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if redact_pii:
        text = redact(text)
    truncated = len(text) > MAX_CHARS
    text = text[:MAX_CHARS]
    if method != "none" and not text:
        warnings.append("No text could be read from this file.")
    return {"text": text, "method": method, "pages": pages, "scanned_pages": scanned,
            "chars": len(text), "truncated": truncated, "warnings": warnings}