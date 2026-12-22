# SAMADHAN grievance-resolution service

Compares a grievance with each department's action-taken remarks (and attached documents), predicts **Completed / In
Progress / Referred / Unclear**, and estimates the overall resolution score. The score uses status probabilities,
complaint relevance, and department role; it is indicative and flags what a human should check. A separate Python
service that the **.NET SAMADHAN portal calls over HTTP**. Inference is CPU-only and local; optional Supabase sync
requires network access. Assessments are persisted in SQLite so a grievance is classified once and its saved result
can be displayed on later visits.

```
app/            the service (FastAPI)           dotnet/        C# client + sample for the portal
  documents.py        PDF / scan / OCR / DOCX     deploy/        Dockerfile, Windows service + IIS notes
  attachment_analysis.py                          docs/          ARCHITECTURE.md, INTEGRATION.md, openapi.json
  repository.py       SQLite grievance storage
  classifier.py       ONNX ensemble               scripts/       eval_attachments.py, make_demo_attachments.py
  rules.py            department + overall rules  training/      how the model was made (Colab notebook)
  main.py             versioned REST API          data/          demo cases + 3 synthetic demo attachments
```

## Run it (Windows)

1. Install Python 3.11/3.12 and **Tesseract OCR** (tick Hindi and Punjabi). See `deploy/windows-server.md`.
2. In this folder:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Copy the pair-model export folder (`config.json`, `seed0\`, `seed1\`, `seed2\`) to `models\status_onnx\`.
4. `python check_model.py`   loads the model, reads a demo scan, prints speed. Fix anything it reports.
5. `python run.py`           opens the demo page at http://127.0.0.1:8000

For the portal: set `SAMADHAN_API_KEY` and `SAMADHAN_UI=0`, run it as a service (`deploy/windows-server.md`), and follow
`dotnet/README.md`. The API contract is in `docs/INTEGRATION.md`.

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `SAMADHAN_MODEL_DIR` | `models/status_onnx` | model folder |
| `SAMADHAN_API_KEY` | none (open) | required `X-API-Key` for `/api/v1` when set |
| `SAMADHAN_UI` | `1` | demo web page at `/`. Use `0` in production |
| `SAMADHAN_DB_PATH` | `data/samadhan.sqlite3` | SQLite database for saved grievances and assessments |
| `SUPABASE_URL` | none | Optional Supabase project URL; dashboard loads saved grievances and assessments on load |
| `SUPABASE_SECRET_KEY` | none | Server-only Supabase secret key; required for private grievance data and result-table writes |
| `SUPABASE_TABLE` | `grievances` | Supabase source table (`id`, `grievance`, `place`, `resolution_remarks`) |
| `SUPABASE_ASSESSMENTS_TABLE` | `grievance_assessments` | Supabase table storing cached model assessments |
| `SAMADHAN_REVIEW_THRESHOLD` | `0.80` | below this status confidence a result goes to a human |
| `SAMADHAN_ATTACHMENT_MODE` | `assist` | `off` ignores attachments |
| `SAMADHAN_ATTACHMENT_REVIEW` | `1` | send attachment-based results to review until validated |
| `SAMADHAN_N_MODELS` | all (3) | fewer ensemble members = faster |
| `SAMADHAN_OCR_LANGS` | `eng+hin+pan` | OCR languages; only installed ones are used |
| `SAMADHAN_OCR_CONCURRENCY` | `2` | parallel OCR jobs |
| `SAMADHAN_MAX_UPLOAD_MB` / `SAMADHAN_MAX_BODY_MB` | `10` / `50` | size limits |
| `TESSERACT_CMD` | auto | path to `tesseract.exe` if not found |

## Live grievance flow

The portal sends a new grievance and its department remarks to `POST /api/v1/grievances`. The service runs the model,
then saves the complaint, department/remark inputs, and assessment JSON to SQLite. Include the portal's stable
grievance ID as `external_id`: a repeated delivery of that ID returns the existing result without running inference.
When remarks change, call `PUT /api/v1/grievances/{id}` with the service's saved record ID to explicitly reassess it.
The dashboard loads saved records through `GET /api/v1/grievances`; refreshing or reopening it does not rerun inference.

The six bundled demo records are inserted into the database only when missing. They are demo seed data, not a live
portal feed. The database defaults to `data/samadhan.sqlite3` and is git-ignored; set `SAMADHAN_DB_PATH` to choose a
durable location and configure backups, access controls, retention, and deletion for your deployment. For production,
if the portal already owns a grievance database, decide whether it should be the system of record and integrate the
service API with that store rather than sharing a local SQLite file across multiple servers.

To enable Supabase import, configure `SUPABASE_URL` and a server-only `SUPABASE_SECRET_KEY` in `.env` (or the service
environment), and ensure the existing `grievance_assessments` table has the schema described in `docs/INTEGRATION.md`.
The publishable key is
not suitable for this server-side access. The service maps `grievance` to complaint text, aliases
`resolution_remarks` to `resolution` for the department action remark, and uses `place` as the displayed location.
The dashboard loads saved assessments without inference; use `POST /api/v1/grievances/refresh-assessments` to
schedule only missing or outdated assessments. Unscored Supabase rows also have a per-row Assess action that scores
the current complaint and resolution remarks without blocking initial dashboard loading.

## Demo script (about 6 minutes)

1. **Grievance dashboard:** the six project demo records are assessed and saved on first use; subsequent loads read the
   saved results. Show the estimated resolution score, overall category, department status labels and expandable
   evidence. Use **Assess new grievance** to persist another record. Scores are indicative.
2. **Header pills:** model loaded, 3-model ensemble, OCR ready, offline.
3. **Example "Sewage overflow":** lead fixed it, supporting only sent an estimate: *Partially Resolved*.
4. **Example "Birth certificate delay":** the remark is just "Complaint resolved." It is flagged as a bare claim and sent to review.
5. **Example "Road repair ... Report is attached":** press Assess with no file (flagged). Attach
   `data/demo_attachments/action_report_scanned.pdf`, press Assess again: the scan is OCR'd and the status comes
   "from attachment" (still sent for review, because document reading is not yet validated).
6. **Attachment reader tab:** upload `referral_letter.png` and show the extracted text, method and language.
7. **Batch tab:** add the complaint, load sample remarks, classify, and inspect both status confidence and complaint relevance.
8. **Model card tab:** distinguish the current pair model from historical metrics for the previous standalone status model.

## Before you trust attachment results

Run `python scripts/eval_attachments.py <folder>` on 100+ real attachments labelled with what each says
(see the script's header). Only if accuracy is good enough for you, set `SAMADHAN_ATTACHMENT_REVIEW=0`.

## What was and was not verified (where this was built)

The deployment config identifies the current model as a complaint/remark pair model with separate status and relevance
outputs. Its training/evaluation report is not yet in this project, so the historical metrics shown in the model card
apply only to the previous standalone status model. The pair model and its resolution score need evaluation against
officer-labelled complaints before operational use.

Do not publish `models/` or any real data to a public repository. `.gitignore` already blocks them.
