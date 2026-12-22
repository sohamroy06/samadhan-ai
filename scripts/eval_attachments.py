"""
Measure how well attachment reading works on REAL files before trusting it.

  1. Put real attachments (PDF / scans / images) in a folder.
  2. Make labels.csv in that folder:  filename,complaint_text,status   (status = what the document itself says:
     Completed / In Progress / Referred / Unclear). 100 files or more gives a usable number.
  3. python scripts/eval_attachments.py path/to/folder

Prints status accuracy and complaint relevance when complaint_text is supplied. This is a diagnostic only; keep
SAMADHAN_ATTACHMENT_REVIEW=1 until performance is validated with real labelled complaint/document pairs.
"""
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import attachment_analysis, documents, settings          # noqa: E402
from app.classifier import StatusClassifier                       # noqa: E402

folder = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "data" / "demo_attachments")
clf = StatusClassifier(settings.MODEL_DIR, n_models=settings.N_MODELS, threads=settings.THREADS)
rows = list(csv.DictReader(open(folder / "labels.csv", encoding="utf-8")))
conf_matrix, ok_all, ok_conf, n_conf = Counter(), 0, 0, 0

print(f"{'file':34} {'expected':12} {'predicted':12} {'conf':>5} {'chars':>6}  note")
if rows and not rows[0].get("complaint_text"):
    print("WARNING: labels.csv has no complaint_text; relevance matching is not being evaluated.")
for r in rows:
    try:
        info = documents.extract_text((folder / r["filename"]).read_bytes(), r["filename"])
    except ValueError as exc:
        print(f"{r['filename']:34} {r['status']:12} {'ERROR':12} {'':>5} {'':>6}  {exc}"); conf_matrix[(r["status"], "ERROR")] += 1; continue
    note = "" if info["language"]["english_ok"] else f"not English ({info['language']['script']})"
    complaint = (r.get("complaint_text") or "").strip() or None
    a = (attachment_analysis.analyze(clf, info["text"], settings.REVIEW_THRESHOLD, complaint_text=complaint)
         if info["language"]["english_ok"] else None)
    pred, p, confident = (a["status"], a["probability"], a["confident"]) if a else ("Unclear", 0.0, False)
    conf_matrix[(r["status"], pred)] += 1
    ok_all += pred == r["status"]
    n_conf += confident; ok_conf += confident and pred == r["status"]
    relevance = f" relevance={a['relevance_probability']:.2f}" if a and a.get("relevance_probability") is not None else ""
    if a and not a.get("relevant", True):
        note = (note + "; " if note else "") + "no relevant passage"
    print(f"{r['filename']:34} {r['status']:12} {pred:12} {p:5.2f} {info['chars']:6}  {note}{relevance}{' mixed' if a and a['mixed'] else ''}")

n = len(rows)
print(f"\nfiles {n} | accuracy overall {ok_all / n:.2f} | confident {n_conf} ({n_conf / n:.0%}) | accuracy on confident {ok_conf / max(n_conf, 1):.2f}")
labels = sorted({k for pair in conf_matrix for k in pair})
print("\nrows = expected, columns = predicted")
print(f"{'':14}" + "".join(f"{l:>13}" for l in labels))
for e in labels:
    print(f"{e:14}" + "".join(f"{conf_matrix[(e, pr)]:>13}" for pr in labels))
if n < 100:
    print(f"\nOnly {n} files: too few to trust. Aim for 100 or more real attachments.")
