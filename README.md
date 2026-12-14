# SAMADHAN grievance-resolution assessment (prototype)

Decision-support tool. Given a citizen's complaint and the remarks of one or more departments, it estimates how far the grievance is resolved, with evidence for a human reviewer. It does not close grievances.

**Status: trained and tested on synthetic data only. Accuracy on real records has not been established.**

## How it works
1. **Department stage (ML).** A fine-tuned DistilBERT reads each department's remark and assigns a status: Completed, Partially Completed, In Progress, Pending, Not Done, Unclear.
2. **Combination stage (rules, `combine.py`).** Department statuses become the overall category. One department finishing never makes the grievance Fully Resolved if another is open.

| Overall category | Rule |
|---|---|
| Fully Resolved | every department Completed |
| Partially Resolved | at least one Completed/Partially Completed, but not all Completed |
| Action Initiated | none done, at least one In Progress |
| Not Resolved | none done or started, at least one Not Done |
| Inconclusive | otherwise, at least one Unclear |
| Pending | otherwise (all Pending) |

Score (0-100) is a weighted average of department credits (Lead counts 1.5x). Credits and weights are assumptions, not calibrated. Confidence is the weakest department probability, reduced when a remark is Unclear. It is not a calibrated probability.

## Folder layout
```
samadhan-ai/
├── backend/   main.py (API + pages), predictor.py, combine.py, attachments.py, evidence_models.py, static/
├── models/    dept_classifier/   (not in git; unzip the exported model here)
├── tests/     run_cases.py, cases.json, score_real_labels.py
├── data/      prepare_real_data.py
├── scripts/   download_models.py
├── requirements.txt
└── README.md
```

## Run it (Windows, VS Code terminal in `samadhan-ai/`)
```
python -m venv .venv
.venv\Scripts\activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install transformers fastapi uvicorn
python backend/main.py
```
Open `http://127.0.0.1:8000/` for the demo page, or `/docs` for the API. `/health` shows the model version. Needs `models/dept_classifier/` containing `config.json`, `model.safetensors`, tokenizer files, `labels.json`, `metadata.json`.

Check it: `python tests/run_cases.py`

## API contract
`POST /assess`
```json
{"complaint_text": "...",
 "records": [{"department": "Public Health Wing", "role": "Lead", "remarks": "..."}]}
```
Response: `resolution_score` (null if Inconclusive), `resolution_category`, `confidence`, `needs_review`, `evidence[]`, `warnings[]`, `department_results[]` (status, probability), `model_version`, `notes[]`. One or more records are accepted. Empty remarks count as Pending.

From Python without HTTP: `GrievancePredictor().predict(complaint_text, records)` in `backend/predictor.py`.

## Attachments and extra signals (added; partly untested)
**Attachment flag.** If a remark points to a document ("Copy attached", "enclosed herewith"), the response warns that the attachment was not read and sets `needs_review`. A remark that only claims completion in generic words ("Complaint resolved") is flagged as a claim without detail.

**Automatic reading.** A record in `POST /assess` may include `"attachments": [{"filename": "reply.pdf", "content_base64": "..."}]` (up to 3 files). If present, they are read automatically and the text is used as `attachment_text`; the response lists what was read in `attachment_reports`. With no attachments nothing changes. The service never fetches files from URLs or paths.

**Reading documents separately.** `POST /extract` (multipart file upload) returns the text of a PDF, image, DOCX or TXT, with phone numbers and e-mails redacted. Send that text back as `attachment_text` on the matching record in `POST /assess`. For now the text is shown to the optional signal models only. It is not used for the status, because the classifier has not been trained on documents.
- Text PDFs: `pypdf` or `pdfplumber`. Scanned PDFs and images need `pytesseract`, `pypdfium2`, Pillow and the Tesseract program with Hindi data (`hin`).
- Limits: 10 MB, 30 pages, 20,000 characters. Content is never stored or logged.
- Status: text paths unit-tested. OCR and real NIC documents untested.

**Three-model signals** (`"use_signals": true`, or set `SAMADHAN_SIGNALS=1`). Adds, next to the assessment:
- relevance of each remark to the complaint (`all-MiniLM-L6-v2` for English, `paraphrase-multilingual-MiniLM-L12-v2` for Hindi/Hinglish),
- coverage of the complaint's points by the remarks,
- NLI cross-checks (`cross-encoder/nli-deberta-v3-base`) of whether each remark reads as resolved, in progress, pending or refused.

They raise warnings when they disagree with the classifier. They do not change the category or score. Thresholds are assumptions. Models load on first use (about 1.3 GB in total). For offline use run `python scripts/download_models.py` once. Not yet run against the real models.

## Known limits
- The complaint text is not used yet. The tool judges what departments say they did, not whether that addresses the complaint. A coverage stage is the next model upgrade.
- One department only: the result cannot show whether other parts of the complaint needed another department.
- Synthetic training data uses a small set of scenario templates in clean English. Real remarks are terser, often boilerplate, and a first check on 280 hand-labelled real remarks gave about 0.28 accuracy before any real training. Treat current outputs as a pipeline demo.
- Score weights and confidence are uncalibrated.

## Switching to real data (when NIC provides it)
1. Get written approval. Keep raw files outside the repo and out of git.
2. `python data/prepare_real_data.py --grievances <file> --actions <file> --outdir data/real_prepared` (confirm the inferred column roles with NIC first).
3. Label `human_status` in `real_annotation_sheet.csv`; a second person labels about 50 rows. Check agreement (`score_real_labels.py --second ...`).
4. Freeze about 100 labelled rows as a test set. Never train on them.
5. Fine-tune on the remaining real labels (optionally starting from the synthetic model), group cross-validation folds by distinct remark text.
6. Compare against always-predict-Unclear and TF-IDF baselines using `score_real_labels.py`.
7. Replace `models/dept_classifier/`, set a new `model_version` in `metadata.json`, rerun `run_cases.py`.
8. Recalibrate score weights and confidence on human-reviewed grievances before showing numbers to users.