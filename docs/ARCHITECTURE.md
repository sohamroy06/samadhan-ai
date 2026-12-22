# Architecture

## Where it sits

```mermaid
flowchart LR
  subgraph Portal["SAMADHAN portal (.NET)"]
    P1[Officer screens] --> P2[Portal backend]
    P2 --> PDB[(Portal database<br/>complaints, remarks, files)]
  end
  P2 -- "HTTPS JSON, X-API-Key<br/>/api/v1/grievances  /extract  /classify" --> SVC
  subgraph SVC["SAMADHAN service (this project, Python, CPU only)"]
    API[FastAPI] --> DOC[documents.py<br/>PDF text, OCR, DOCX]
    API --> CLF[classifier.py<br/>3 x roberta-base pair-model int8 ONNX]
    API --> LDB[(SQLite<br/>saved grievance + assessment)]
    DOC --> ATT[attachment_analysis.py<br/>pick passages, classify, combine]
    ATT --> CLF
    CLF --> RULES[rules.py<br/>status + relevance per department,<br/>category, score, review flag]
  end
  RULES -- saved assessment JSON --> LDB
  LDB -- stored result on GET --> API
  API -- assessment JSON --> P2
  API -- "GET source rows / upsert results" --> SUP[(Supabase)]
```

The service persists complaint text, department names/roles/remarks, and the assessment JSON in SQLite. Attachment
bytes and uploaded files are not retained. The local demo database is the service's system of record; production
deployments should choose a durable protected location or integrate with the portal's existing database.

When Supabase is configured, dashboard reads first pull source rows from Supabase. New or changed complaint/action
text is assessed once, and the result is written to both SQLite and the separate Supabase assessment table. Reloads
reuse that saved assessment; the model stays local, while the data sync requires network access.

## Live intake, step by step (`POST /api/v1/grievances`)

```mermaid
sequenceDiagram
  participant Portal
  participant API as service
  participant OCR as documents.py
  participant M as pair model
  Portal->>API: external_id + complaint + departments [remarks, files]
  loop each department
    API->>OCR: extract text (PDF text / OCR scan / DOCX / TXT), mask phone/email/ID
    OCR-->>API: text, method, pages, language
  end
  API->>M: classify complaint + all remarks (one batch)
  loop departments with readable English attachment text
    API->>M: compare complaint with up to 8 best document passages
  end
  API->>API: combine status probabilities, relevance, and role into score
  API->>DB: save input + assessment JSON
  API-->>Portal: saved record ID + assessment
  Portal->>API: GET /api/v1/grievances after reload
  API->>DB: read saved result (no inference)
  DB-->>API: stored record
  API-->>Portal: saved assessment
```

`external_id` is an optional stable ID supplied by the portal. Repeated `POST` requests with an existing ID return the
saved result without inference. To deliberately recalculate after remarks change, use `PUT /api/v1/grievances/{id}`.

## Two stages on purpose

| Stage | File | What it does | Learned or rules |
|---|---|---|---|
| 1 | `classifier.py` | Complaint + remark in, status probabilities and complaint-relevance probability out | Learned pair model |
| 2 | `rules.py` | Many departments in, one category, score, warnings and review flag out | Hand-written aggregation |

The score is the role-weighted mean of each department's expected status credit multiplied by its complaint-relevance
probability. Credits (Completed 100, In Progress 25, Referred 10, Pending 10, Unclear 15) and role weights are
transparent assumptions, not calibrated values. The category still summarizes predicted department statuses; it is
not a calibrated score band.

## How an attachment is used

Attachments are **assistive** and their predictions have not yet been validated on real documents:

1. Text is extracted. Scanned pages are OCR'd with Tesseract. Phone, email and ID-like numbers are masked.
2. If the text is mostly Hindi or Punjabi, it is **not** given to the (English-only) model. The result says so and goes to review.
3. The document is cut into windows of about 600 characters. The 8 windows with the most action words are paired with
   the complaint. Only relevant, confident, non-Unclear windows count. The most confident one decides; disagreement
   between windows is flagged as "mixed".
4. Per department:

| Remark | Attachment | Result |
|---|---|---|
| clear and confident | agrees | remark status, no extra flag |
| clear and confident | disagrees | remark status, **conflict flagged, review** |
| unclear, low confidence, or only "report attached" | confident status | **attachment status**, shown as "from attachment" |
| none | confident status | attachment status |
| any | unreadable, non-English, or no confident passage | remark status (or Unclear), **issue flagged, review** |

Anything decided from an attachment is sent to a human (`SAMADHAN_ATTACHMENT_REVIEW=1`) until accuracy on real NIC
documents is measured with `scripts/eval_attachments.py`. Set `SAMADHAN_ATTACHMENT_MODE=off` to ignore attachments entirely.

## Human in the loop

A result needs review when any of these holds: status confidence below the threshold (default 0.80), complaint relevance
below the model threshold, category Inconclusive, a department gave nothing usable, a remark only claims completion
("Complaint resolved."), a remark only points to an attachment that could not be used, remark and attachment disagree,
or the status came from an attachment. Historical confidence metrics are for the previous standalone status model.

## Design decisions

- **FastAPI as a separate service, not inside the .NET app.** The model runs on ONNX Runtime with Python tooling for OCR; the
  portal talks to it over plain HTTP, so neither side cares what the other is written in. `docs/openapi.json` is the contract.
- **CPU only, offline, no PyTorch at serving time.**
- **Saved inputs/results, request bodies never logged.** The SQLite database stores complaint text and remarks needed
  to display/review prior results. Attachment bytes are not retained. Logs hold method, path, status, time and a request id.
- **API key + internal network.** `X-API-Key` on every `/api/v1` call. `/health` is open for load balancers.
- **Starts without the model.** `/health` reports "degraded"; assess calls return a clear 503 instead of crashing.
- **Heavy work is bounded.** Upload size, pages read, scanned pages OCR'd, concurrent OCR jobs and total body size all have limits.

## Known weak points

- Training details/evaluation for the deployed pair model are not yet included in this repository. Historical status-only metrics do not validate the current model.
- `Completed` includes refusals and bare claims. It is not proof of a fix.
- Score weights and credits are assumptions, not calibrated against officer decisions.
- Relevance threshold and the relevance-adjusted score have not been independently evaluated.
- Attachment reading is a heuristic, unvalidated on real NIC documents. OCR on poor scans, handwriting and stamps will be weak.
- English only for classification. Hindi/Punjabi documents are detected and routed to a person, not understood.
- The complaint text is paired with each remark, but relevance performance for the pair model has not yet been independently evaluated.
