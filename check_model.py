"""Run this before the demo or after a deployment:  python check_model.py
Loads the model, classifies a few remarks, reads a demo scan, prints speed. Fails loudly if anything is wrong."""
import time

from app import attachment_analysis, documents, settings
from app.classifier import StatusClassifier

clf = StatusClassifier(settings.MODEL_DIR, n_models=settings.N_MODELS, threads=settings.THREADS)
print("model       :", clf.info())
complaint = "The sewer is overflowing near the market because a pipe is blocked. Please clear it."
tests = ["The sewer line was desilted and the flow was tested.",
         "Work on the sewer repair is in progress.",
         "The matter has been forwarded to the Municipal Corporation for necessary action.",
         "Report is attached."]
for t, p in zip(tests, clf.classify(tests, complaint_text=complaint)):
    relevance = f" relevance={p['relevance_probability']:.3f}" if p["relevance_probability"] is not None else ""
    print(f"  {p['status']:12} status-confidence={p['probability']:.3f}{relevance}  {t}")
print(f"speed       : {clf.benchmark(tests[0], complaint_text=complaint):.0f} ms per single remark "
      f"({len(clf.sessions)} model(s) in the ensemble)")

caps = documents.capabilities()
print("attachments :", caps)
if not caps["ocr"]:
    print("  WARNING: OCR is not available. Scanned files will not be read. Install Tesseract (see deploy/windows-server.md).")
elif caps["ocr_missing_languages"]:
    print("  note: OCR language data missing for", caps["ocr_missing_languages"], "(Hindi/Punjabi text will not be read)")
demo = settings.DATA_DIR / "demo_attachments" / "action_report_scanned.pdf"
if demo.exists():
    t0 = time.perf_counter()
    info = documents.extract_text(demo.read_bytes(), demo.name)
    a = attachment_analysis.analyze(clf, info["text"], settings.REVIEW_THRESHOLD, complaint_text=complaint)
    print(f"demo scan   : {info['method']}, {info['chars']} chars read in {time.perf_counter() - t0:.1f}s -> "
          f"{a['status'] if a else 'no text'} ({a['probability']:.2f})" if a else f"demo scan   : {info['method']}, no usable text")
print("OK. Start the demo page with:  python run.py")
