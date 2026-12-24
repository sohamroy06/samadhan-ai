# API contract for the portal team

Base URL: wherever you deploy it, for example `http://10.0.0.5:8000/`. Full typed contract: `docs/openapi.json`
(also live at `/openapi.json` and `/docs` when the service runs). All bodies are UTF-8 JSON except `/extract` (multipart).

## Authentication
If `SAMADHAN_API_KEY` is set on the service, send `X-API-Key: <key>` on every `/api/v1` call. Missing or wrong key: `401`.
`GET /health` needs no key. Optional header `X-Request-ID` is echoed back and appears in the service log; it is generated if absent.

## Endpoints

| Method and path | Purpose |
|---|---|
| `GET /health` | Liveness. `{"status":"ok"}` or `{"status":"degraded"}` (model not loaded). No key. |
| `GET /api/v1/health` | Model version, review threshold, attachment mode, OCR capabilities. |
| `POST /api/v1/assess` | **Main call.** One grievance with its department remarks and attachments. |
| `POST /api/v1/grievances` | Assess and store a grievance. Send `external_id` for idempotent delivery. |
| `GET /api/v1/grievances` | List saved assessments (`limit` 1-500, `offset` 0+); does not invoke the model. |
| `GET /api/v1/grievances/{id}` | Read a saved assessment by service record ID; does not invoke the model. |
| `PUT /api/v1/grievances/{id}` | Reassess and replace saved inputs/result after new remarks arrive. |
| `POST /api/v1/extract` | One file (multipart field `file`) to its text. Call at upload time, keep the text. |
| `POST /api/v1/classify` | Up to 500 remarks to a status and (when complaint text is supplied) complaint relevance. |

## One-off `POST /api/v1/assess`

This endpoint runs an assessment without storing it. For the live save-and-reload workflow, use
`POST /api/v1/grievances` below.

```json
{
  "complaint_text": "Sewage is overflowing near the market.",
  "records": [
    { "department": "Public Health Wing", "role": "Lead",
      "remarks": "Report is attached.",
      "attachments": [ { "filename": "action_report.pdf", "content_base64": "JVBERi0xLjQK..." } ] },
    { "department": "Engineering Wing", "role": "Supporting",
      "remarks": "Estimate sent for sanction.",
      "attachment_text": "text you got earlier from /extract (use this OR attachments)" }
  ]
}
```
Limits: 20 departments, 3 attachments per department, 5000 characters per remark, 10 MB per file, 50 MB per request.
Supported files: PDF (text or scanned), PNG/JPEG/TIFF/BMP/WEBP, DOCX, TXT. `role` is `Lead` or `Supporting` (Lead weighs more in the score).

Response (shortened):
```json
{
  "resolution_category": "Partially Resolved",
  "resolution_score": 64,
  "confidence": 0.93,
  "needs_review": true,
  "evidence": ["Public Health Wing (Lead): reports the work as completed [from attachment]", "..."],
  "warnings": ["Status taken from the attachment, not the remark, for: Public Health Wing. ..."],
  "department_results": [
    { "department": "Public Health Wing", "role": "Lead", "status": "Completed", "status_source": "attachment",
      "probability": 0.96, "relevance_probability": 0.91,
      "probs": {"Completed": 0.96, "In Progress": 0.02, "Referred": 0.01, "Unclear": 0.01},
      "conflict": false, "bare_claim": false,
      "attachment": { "used": true, "status": "Completed", "probability": 0.96, "snippet": "The line was desilted ...",
                      "files": [ { "filename": "action_report.pdf", "method": "ocr", "pages": 1, "scanned_pages": 1, "chars": 379 } ],
                      "issue": null } }
  ],
  "model_version": "2.0-pair-roberta-base", "review_threshold": 0.8, "relevance_threshold": 0.29,
  "attachment_mode": "assist", "elapsed_ms": 1840
}
```
| Field | Values |
|---|---|
| `resolution_category` | Fully Resolved, Partially Resolved, Action Initiated, Pending, Inconclusive |
| `resolution_score` | 0-100, `null` when Inconclusive. Role-weighted expected status credit multiplied by complaint relevance; indicative, not calibrated. |
| `status` | Completed, In Progress, Referred, Unclear, Pending (no remarks and no usable attachment) |
| `relevance_probability` | Model estimate that the department remark/document addresses the complaint; `null` if no complaint text was supplied. |
| `status_source` | `remark`, `attachment`, `none` |
| `needs_review` | `true` means an officer should look before anyone relies on it |

Individual attachment problems (bad base64, unsupported type, unreadable scan, Hindi text) **do not fail the call**. They
appear in `department_results[].attachment.files[].error` / `.issue` and set `needs_review`.

## Persistent grievance lifecycle

For a live grievance, send its portal ID as `external_id` with the same complaint and `records` fields used by
`POST /api/v1/assess`:

```json
{
  "external_id": "2026-001234",
  "complaint_text": "Sewage is overflowing near the market.",
  "records": [{ "department": "Public Health Wing", "role": "Lead", "remarks": "The line was cleared." }]
}
```

`POST /api/v1/grievances` runs inference once, saves the input and assessment, and returns a service `id` plus
`assessment`. A duplicate `external_id` returns the previously saved record with `"cached": true`; it does not use
the new request body or rerun inference. Save the service `id` alongside the portal grievance ID. When department
remarks change, `PUT /api/v1/grievances/{id}` explicitly reruns inference and updates the saved record. `GET` list and
detail responses read the stored JSON only.

The dashboard seeds the six bundled examples only when their `demo:<sample-id>` external IDs are absent. It then
loads database records; reloading the dashboard does not call the model for saved cases.

## Supabase source sync

When `SUPABASE_URL` and `SUPABASE_SECRET_KEY` are configured, the first-page request
(`GET /api/v1/grievances?offset=0`) fetches paginated rows and saved assessments, then hydrates local SQLite without
running inference. Later pages read the local results without repeating the fetch. The mapping is:

| Supabase field | Use |
|---|---|
| `record_id` | Grievance primary key; used to associate saved assessments |
| `id` | Preserved as the dashboard's stable external ID and assessment table's `grievance_id` |
| `grievance` | Complaint text |
| `place` | Dashboard location |
| `resolution_remarks` | One department's action-taken remark; aliased internally to `resolution` |

Each row becomes one `Lead` department record. The Supabase SELECT aliases `resolution_remarks` to `resolution`, so
Saved assessments are joined by `grievances.record_id = grievance_assessments.grievance_record_id`; the `grievance_id`
text key is not used for matching. Existing assessment JSON is returned as saved, even when its source hash is stale.
Missing or outdated assessments can be generated separately with `POST /api/v1/grievances/refresh-assessments`; this
returns immediately and processes only missing or changed source hashes in the background. Poll
`GET /api/v1/grievances/refresh-assessments/status` to see whether it is running, completed, or failed. Results are
written to the existing assessment table and cached in local SQLite after every 100 completed model evaluations,
with a final partial batch saved when processing finishes. New assessment `grievance_id` values are unique per source
record (`id:record_id`); existing keys are retained for updates. If a later batch fails, previously checkpointed
assessments remain saved. The source table is never modified, and this service does not create or alter either
Supabase table.

For one unscored dashboard row, `POST /api/v1/grievances/supabase/{id}/assess` reads the current complaint and
`resolution_remarks`, runs the existing model pipeline, saves the assessment linked by `record_id`, and returns the
scored dashboard record. It reuses an existing current assessment instead of running inference again.

The existing `grievance_assessments` table must expose `grievance_id` (text primary key),
`grievance_record_id` (bigint foreign key to `grievances.record_id`), `source_hash`, `assessment` (jsonb), and
`assessed_at`. Set `SUPABASE_TABLE` or `SUPABASE_ASSESSMENTS_TABLE` if your table names differ. Use the server-only
Supabase secret key in `.env` or the server's secret manager. A publishable
key is intended for clients and is not accepted for server-side grievance access; do not make private grievance rows
public through permissive `anon` RLS policies. Never commit `.env` or include secret keys in browser code.
Supabase errors include the operation/table and safe database error codes; `42703` means a referenced column is
missing. Response details that could contain grievance data are not echoed.

`.env` is loaded from the project root and is git-ignored. If a Supabase URL is configured without a server secret key,
the dashboard reports the missing configuration and does not fall back to demo seed data. Supabase errors are surfaced
as API errors; check that the source/result table exists and that the server key has access.

The default SQLite file is `data/samadhan.sqlite3`, configurable with `SAMADHAN_DB_PATH`. It stores complaint text,
department names/roles/remarks, and assessment JSON, but not uploaded attachment bytes. This database contains
grievance data: protect the file, backups, and access; define retention/deletion; and use HTTPS plus `SAMADHAN_API_KEY`
when exposed to the portal. A multi-server production deployment should use a shared durable database or persist in
the portal's database rather than relying on a server-local SQLite file.

## `POST /api/v1/classify`
Send `{ "complaint_text": "...", "texts": ["department remark", "..."] }` to score relevance for each remark.
`complaint_text` is optional for backward compatibility; without it, `relevance_probability` is `null` and the
endpoint returns status predictions only (it does not calculate the grievance-level aggregate resolution score).

## `POST /api/v1/extract`
`curl -H "X-API-Key: $KEY" -F "file=@scan.pdf" http://host:8000/api/v1/extract` returns
`{filename, text, method, pages, scanned_pages, chars, truncated, language{script,english_ok}, warnings[]}`.
`method` is `pdf_text`, `ocr`, `pdf_text+ocr`, `docx`, `txt`. Phone, email and 9+ digit numbers are masked in `text`.

## Errors
Always `{"error": {"code", "message", "request_id", "details"}}`.

| HTTP | `code` | Meaning |
|---|---|---|
| 401 | `unauthorized` | Missing or wrong API key |
| 413 | `payload_too_large` | Body over 50 MB |
| 422 | `validation_error` | Bad request. `details` lists the fields. |
| 502 | `supabase_unavailable` | Supabase request failed; safe database error codes are included when available. |
| 503 | `supabase_not_configured` | Set a server-only Supabase secret key; publishable keys are not used for private server access. |
| 503 | `model_unavailable` | Model files missing or failed to load. Retry later. |
| 500 | `internal_error` | Unexpected. Report the `request_id`. |

## Behaviour you should plan for
- **Latency:** about 0.2-0.5 s for remarks alone; plus roughly 1-3 s per scanned page. Use a 120 s client timeout. Pre-extract files with `/extract` to keep `/assess` fast.
- **Idempotent grievance create.** Use `external_id` on `POST /api/v1/grievances`; duplicate deliveries return the
  saved result without inference. `/api/v1/assess` remains a non-persisting one-off endpoint.
- **Thresholds:** `review_threshold` and `relevance_threshold` are returned with model/results; store them with the result.
- **Saved results:** the service stores `model_version` with its SQLite assessment. The portal may also store its own
  copy or use its existing database as the system of record.
- **Data protection:** remarks and files are personal data. Use HTTPS if the call leaves the machine, keep the service on the internal network, and do not forward `request_id`-less error text to citizens.
