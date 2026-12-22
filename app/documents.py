"""
documents.py - pre-processing for attachments: text out of PDF / scanned PDF / image / DOCX / TXT.

  text PDF      read with pypdfium2 (no OCR needed)
  scanned PDF   pages with almost no text are rendered and OCR'd with Tesseract
  image         PNG / JPEG / TIFF / BMP / WEBP, OCR'd with Tesseract
  DOCX, TXT     read directly

Degrades gracefully: if a library or Tesseract is missing, it returns what it can plus a warning.
It never stores or logs document content. Personal details are masked (pattern-based) before the text
leaves this module. That masking is best effort and will miss names.
"""
from __future__ import annotations

import functools
import io
import os
import re
import shutil
import threading
from importlib.util import find_spec

from . import settings

MIN_CHARS_PER_PAGE = 40     # fewer characters than this: page is treated as scanned
_WIN_TESSERACT = (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe")
_ocr_slots = threading.BoundedSemaphore(max(1, settings.OCR_CONCURRENCY))

# ------------------------------------------------------------------ redaction
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(?:\+?91[-\s]?)?[6-9]\d{9}(?!\d)")
_AADHAAR = re.compile(r"(?<!\d)\d{4}\s\d{4}\s\d{4}(?!\d)")
_LONGNUM = re.compile(r"(?<!\d)\d{9,}(?!\d)")


def redact(text: str) -> str:
    text = _EMAIL.sub("[EMAIL]", text)
    text = _AADHAAR.sub("[ID_NUMBER]", text)
    text = _PHONE.sub("[PHONE]", text)
    return _LONGNUM.sub("[NUMBER]", text)


# ------------------------------------------------------------------- language
_LAT, _DEV, _GUR = re.compile(r"[A-Za-z]"), re.compile(r"[\u0900-\u097F]"), re.compile(r"[\u0A00-\u0A7F]")


def detect_language(text: str) -> dict:
    """Script mix of the text. The status model reads English only, so english_ok gates its use."""
    lat, dev, gur = len(_LAT.findall(text)), len(_DEV.findall(text)), len(_GUR.findall(text))
    total = lat + dev + gur
    if total < 15:
        return {"script": "unknown", "latin_share": 0.0, "english_ok": False}
    share = lat / total
    script = ("latin" if share >= 0.7 else "devanagari" if dev / total >= 0.6 else
              "gurmukhi" if gur / total >= 0.6 else "mixed")
    return {"script": script, "latin_share": round(share, 3), "english_ok": share >= 0.7}


# ----------------------------------------------------------------------- OCR
@functools.lru_cache(maxsize=1)
def _tesseract():
    if not find_spec("pytesseract") or not find_spec("PIL"):
        return None
    import pytesseract
    cmd = settings.TESSERACT_CMD or shutil.which("tesseract") or next((p for p in _WIN_TESSERACT if os.path.exists(p)), None)
    if not cmd:
        return None
    pytesseract.pytesseract.tesseract_cmd = cmd
    return pytesseract


@functools.lru_cache(maxsize=1)
def ocr_languages() -> tuple[str, list[str]]:
    """(language string for Tesseract, configured languages that are NOT installed)."""
    t = _tesseract()
    if t is None:
        return "", []
    try:
        have = set(t.get_languages(config=""))
    except Exception:
        have = {"eng"}
    want = [l for l in settings.OCR_LANGS.split("+") if l]
    use = [l for l in want if l in have] or (["eng"] if "eng" in have else [])
    return "+".join(use), [l for l in want if l not in have]


def capabilities() -> dict:
    lang, missing = ocr_languages()
    return {"pdf": bool(find_spec("pypdfium2")), "docx": bool(find_spec("docx")), "image": bool(find_spec("PIL")),
            "ocr": _tesseract() is not None and bool(lang), "ocr_languages": lang.split("+") if lang else [],
            "ocr_missing_languages": missing, "max_upload_mb": settings.MAX_UPLOAD_BYTES // (1024 * 1024),
            "pdf_max_pages": settings.PDF_MAX_PAGES, "ocr_max_pages": settings.OCR_MAX_PAGES}


def _prep(img):
    from PIL import ImageOps
    img = ImageOps.exif_transpose(img).convert("L")
    if img.width < 1500 or img.width > 3500:                  # OCR likes roughly 300 dpi
        w = 1500 if img.width < 1500 else 3500
        img = img.resize((w, max(1, int(img.height * w / img.width))))
    return ImageOps.autocontrast(img)


def _ocr(img, warnings: list[str]) -> str:
    t = _tesseract()
    lang, missing = ocr_languages()
    if missing:
        msg = f"OCR language data not installed: {', '.join(missing)}. Text in those scripts will not be read."
        if msg not in warnings:
            warnings.append(msg)
    with _ocr_slots:
        try:
            return t.image_to_string(_prep(img), lang=lang, timeout=settings.OCR_TIMEOUT_S)
        except RuntimeError:                                   # pytesseract raises RuntimeError on timeout
            warnings.append("OCR timed out on a page; it was skipped.")
        except Exception as exc:
            warnings.append(f"OCR failed on a page ({type(exc).__name__}).")
    return ""


# -------------------------------------------------------------------- formats
def _is_image(d: bytes) -> bool:
    return (d[:8] == b"\x89PNG\r\n\x1a\n" or d[:3] == b"\xff\xd8\xff" or d[:4] in (b"II*\x00", b"MM\x00*")
            or d[:2] == b"BM" or (d[:4] == b"RIFF" and d[8:12] == b"WEBP"))


def _pdf(data: bytes, warnings: list[str]):
    if not find_spec("pypdfium2"):
        warnings.append("pypdfium2 is not installed, so PDFs cannot be read.")
        return "", "none", 0, 0
    import pypdfium2 as pdfium
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception:
        warnings.append("The PDF could not be opened (password-protected or damaged).")
        return "", "none", 0, 0
    try:
        total = len(pdf)
        n = min(total, settings.PDF_MAX_PAGES)
        if total > n:
            warnings.append(f"Only the first {n} of {total} pages were read.")
        texts, scan_idx = [], []
        for i in range(n):
            page = pdf[i]
            tp = page.get_textpage()
            t = tp.get_text_range() or ""
            tp.close()
            texts.append(t)
            if len(t.strip()) < MIN_CHARS_PER_PAGE:
                scan_idx.append(i)
            page.close()
        scanned = len(scan_idx)
        method = "pdf_text"
        if scan_idx:
            if _tesseract() is None or not ocr_languages()[0]:
                warnings.append(f"{scanned} page(s) look scanned and OCR (Tesseract) is not available, so they were not read.")
            else:
                todo = scan_idx[:settings.OCR_MAX_PAGES]
                if len(scan_idx) > len(todo):
                    warnings.append(f"Only {len(todo)} of {scanned} scanned pages were OCR'd.")
                for i in todo:
                    page = pdf[i]
                    texts[i] = _ocr(page.render(scale=3).to_pil(), warnings)
                    page.close()
                method = "ocr" if scanned == n else "pdf_text+ocr"
        return "\n".join(texts), method, total, scanned
    finally:
        pdf.close()


def _image(data: bytes, warnings: list[str]):
    from PIL import Image, ImageSequence
    try:
        img = Image.open(io.BytesIO(data))
        frames = [f.copy() for f in ImageSequence.Iterator(img)][:settings.OCR_MAX_PAGES]
    except Exception:
        raise ValueError("The image could not be read.")
    if _tesseract() is None or not ocr_languages()[0]:
        warnings.append("OCR (Tesseract) is not available, so the image was not read.")
        return "", "none", len(frames)
    return "\n".join(_ocr(f, warnings) for f in frames), "ocr", len(frames)


def _docx(data: bytes, warnings: list[str]) -> str:
    if not find_spec("docx"):
        warnings.append("python-docx is not installed, so DOCX files cannot be read.")
        return ""
    import docx
    try:
        d = docx.Document(io.BytesIO(data))
    except Exception:
        raise ValueError("The DOCX file could not be read.")
    parts = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


# ------------------------------------------------------------------- main API
def extract_text(data: bytes, filename: str = "", redact_pii: bool = True) -> dict:
    """
    Returns {text, method, pages, scanned_pages, chars, truncated, language, warnings}.
    Raises ValueError only for unusable input (empty, too large, unsupported, corrupt image/docx).
    """
    if not data:
        raise ValueError("The file is empty.")
    if len(data) > settings.MAX_UPLOAD_BYTES:
        raise ValueError(f"The file is larger than {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    warnings: list[str] = []
    name = (filename or "").lower()
    pages = scanned = 0
    method = "none"

    if data[:5] == b"%PDF-":
        text, method, pages, scanned = _pdf(data, warnings)
    elif _is_image(data):
        if not find_spec("PIL"):
            raise ValueError("Pillow is not installed, so images cannot be read.")
        text, method, pages = _image(data, warnings)
        scanned = pages
    elif data[:2] == b"PK" and name.endswith(".docx"):
        text, method = _docx(data, warnings), "docx"
    elif name.endswith(".txt"):
        text, method = data.decode("utf-8", errors="replace"), "txt"
    else:
        raise ValueError("Unsupported file type. Use PDF, an image (PNG/JPEG/TIFF), DOCX or TXT.")

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    language = detect_language(text)
    if language["english_ok"] and len(text) >= 150:     # English read fine: a missing Hindi/Punjabi pack is not news here
        warnings = [w for w in warnings if not w.startswith("OCR language data not installed")]
    if redact_pii:
        text = redact(text)
    truncated = len(text) > settings.MAX_TEXT_CHARS
    text = text[:settings.MAX_TEXT_CHARS]
    if method != "none" and not text:
        warnings.append("No text could be read from this file.")
    return {"text": text, "method": method, "pages": pages, "scanned_pages": scanned, "chars": len(text),
            "truncated": truncated, "language": language, "warnings": warnings}
