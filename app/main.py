"""
main.py - HTTP layer. Versioned REST API for the SAMADHAN (.NET) portal to call server-to-server.

  python run.py          then open http://127.0.0.1:8000   (demo UI; set SAMADHAN_UI=0 in production)

  GET  /health                  liveness, no auth (for load balancers / IIS ARR)
  GET  /api/v1/health           model, capabilities (OCR etc.)
  POST /api/v1/assess           the main call: complaint + department remarks (+ attachments) -> assessment
  POST /api/v1/classify         many remarks -> status each (batch)
  POST /api/v1/extract          one file (multipart) -> extracted text. Call it when a file is uploaded, keep the text.

POST /api/v1/grievances stores each assessment in SQLite; GET returns saved results without rerunning the model.
If SAMADHAN_API_KEY is set, every /api/v1 call must send  X-API-Key: <key>.
Request bodies are never logged. Errors are always {"error": {"code","message","request_id"}}.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import documents, repository, settings
from .classifier import StatusClassifier
from .schemas import (AssessIn, AssessOut, ClassifyIn, ClassifyOut, ErrorOut, ExtractOut, GrievanceCreateIn,
                      HealthOut, StoredGrievanceListOut, StoredGrievanceOut)
from .security import require_api_key
from .service import run_assessment, run_classify
from .supabase import SupabaseError
from .supabase_sync import (assess_supabase_grievance as assess_one_supabase_grievance,
                            load_supabase_grievances, sync_grievances)

log = logging.getLogger("samadhan")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
STATIC = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.clf, app.state.load_error = None, None
    app.state.supabase_refresh_status = {"status": "idle"}
    repository.initialize(settings.DATABASE_PATH)
    try:
        app.state.clf = StatusClassifier(settings.MODEL_DIR, n_models=settings.N_MODELS, threads=settings.THREADS)
        log.info("model loaded: %s", app.state.clf.info())
    except Exception as exc:      # keep the app up so /health says what is wrong
        app.state.load_error = f"{type(exc).__name__}: {exc}"
        log.error("model NOT loaded: %s", app.state.load_error)
    caps = documents.capabilities()
    log.info("attachments: mode=%s ocr=%s languages=%s missing=%s", settings.ATTACHMENT_MODE, caps["ocr"],
             caps["ocr_languages"], caps["ocr_missing_languages"])
    if not settings.API_KEY:
        log.warning("SAMADHAN_API_KEY is not set: the API is open. Set it before connecting the portal.")
    yield


app = FastAPI(title="SAMADHAN grievance-resolution service", version="1.0.0", lifespan=lifespan,
              description="Reads department action-taken remarks and attachments and assesses whether a grievance is resolved. "
                          "New grievance assessments can be persisted and retrieved without rerunning the model. "
                          "Decision support for human verification.")
ERR = {401: {"model": ErrorOut}, 404: {"model": ErrorOut}, 422: {"model": ErrorOut},
       502: {"model": ErrorOut}, 503: {"model": ErrorOut}}


# ------------------------------------------------------------ middleware, errors
@app.middleware("http")
async def request_context(request: Request, call_next):
    rid = (request.headers.get("x-request-id") or uuid.uuid4().hex)[:64]
    request.state.request_id = rid
    t0 = time.perf_counter()
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > settings.MAX_BODY_BYTES:
        response = _error(413, "payload_too_large", f"Request body is larger than {settings.MAX_BODY_BYTES // (1024 * 1024)} MB.", rid)
    else:
        response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    log.info("rid=%s %s %s -> %s %dms", rid, request.method, request.url.path, response.status_code,
             (time.perf_counter() - t0) * 1000)       # path and status only, never the body
    return response


def _error(status: int, code: str, message: str, rid: str | None, details: list | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message, "request_id": rid,
                                                               "details": details}})


_CODES = {401: "unauthorized", 404: "not_found", 413: "payload_too_large", 422: "validation_error", 503: "model_unavailable"}


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    return _error(exc.status_code, _CODES.get(exc.status_code, "error"), str(exc.detail), getattr(request.state, "request_id", None))


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    details = [{"field": ".".join(str(p) for p in e["loc"] if p != "body"), "message": e["msg"]} for e in exc.errors()]
    return _error(422, "validation_error", "The request is not valid.", getattr(request.state, "request_id", None), details)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    rid = getattr(request.state, "request_id", None)
    log.exception("rid=%s unhandled error", rid)            # stack trace only, no request content
    return _error(500, "internal_error", "Unexpected server error. Quote the request_id when reporting it.", rid)


@app.exception_handler(SupabaseError)
async def supabase_error(request: Request, exc: SupabaseError):
    rid = getattr(request.state, "request_id", None)
    status = 503 if exc.configuration else 502
    code = "supabase_not_configured" if exc.configuration else "supabase_unavailable"
    log.warning("rid=%s Supabase request failed (status=%d code=%s)", rid, status, exc.remote_code or "unavailable")
    return _error(status, code, str(exc), rid)


def _clf(request: Request) -> StatusClassifier:
    clf = request.app.state.clf
    if clf is None:
        raise HTTPException(status_code=503, detail=f"Model not loaded. {request.app.state.load_error}")
    return clf


# ----------------------------------------------------------------------- routes
@app.get("/health", include_in_schema=False)
def liveness(request: Request):
    return {"status": "ok" if request.app.state.clf else "degraded"}


v1 = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])


@v1.get("/health", response_model=HealthOut, responses=ERR)
def health(request: Request):
    clf = request.app.state.clf
    return {"model_loaded": clf is not None, "error": request.app.state.load_error, "model": clf.info() if clf else None,
            "review_threshold": settings.REVIEW_THRESHOLD, "attachment_mode": settings.ATTACHMENT_MODE,
            "attachments_need_review": settings.ATTACHMENT_REVIEW, "capabilities": documents.capabilities(),
            "auth_required": bool(settings.API_KEY), "model_dir": str(settings.MODEL_DIR) if settings.UI_ENABLED else None,
            "supabase_enabled": settings.SUPABASE_ENABLED,
            "supabase_source_requested": settings.SUPABASE_SOURCE_REQUESTED,
            "supabase_warning": settings.SUPABASE_WARNING}


@v1.post("/assess", response_model=AssessOut, responses=ERR)
def assess(body: AssessIn, request: Request):
    """Assess one grievance. Attachments are base64 in the JSON, or pre-extracted text via /extract."""
    return run_assessment(_clf(request), body)


@v1.post("/grievances", response_model=StoredGrievanceOut, responses=ERR)
def create_grievance(body: GrievanceCreateIn, request: Request):
    """Assess and persist a grievance; repeated external IDs return the original saved assessment."""
    external_id = body.external_id.strip() if body.external_id else None
    with repository.external_id_lock(external_id):
        if external_id:
            existing = repository.get_by_external_id(settings.DATABASE_PATH, external_id)
            if existing:
                existing["cached"] = True
                return existing
        assessment = run_assessment(_clf(request), body)
        stored, cached = repository.save_assessment(settings.DATABASE_PATH, external_id, body, assessment)
        stored["cached"] = cached
        return stored


@v1.get("/grievances", response_model=StoredGrievanceListOut, responses=ERR)
def list_grievances(limit: int = Query(default=100, ge=1, le=500),
                    offset: int = Query(default=0, ge=0)):
    """Load configured Supabase rows and saved assessments without running inference."""
    if settings.SUPABASE_SOURCE_REQUESTED and offset == 0:
        load_supabase_grievances(settings.DATABASE_PATH)
    return repository.list_grievances(settings.DATABASE_PATH, limit, offset)


def _refresh_supabase_assessments(application: FastAPI, clf: StatusClassifier, db_path: Path) -> None:
    application.state.supabase_refresh_status = {"status": "running"}
    try:
        result = sync_grievances(lambda: clf, db_path)
        application.state.supabase_refresh_status = {"status": "completed", **result}
        log.info("Supabase assessment refresh completed: %s", result)
    except SupabaseError as exc:
        application.state.supabase_refresh_status = {"status": "failed", "error": str(exc)}
        log.warning("Supabase assessment refresh failed: %s", exc)
    except Exception:
        application.state.supabase_refresh_status = {
            "status": "failed",
            "error": "Assessment refresh failed unexpectedly. Check the service log.",
        }
        log.exception("Supabase assessment refresh failed unexpectedly")


@v1.post("/grievances/refresh-assessments", status_code=202, responses=ERR)
def refresh_supabase_assessments(request: Request, background_tasks: BackgroundTasks):
    """Schedule assessment of only missing or source-outdated Supabase rows."""
    if not settings.SUPABASE_ENABLED:
        raise SupabaseError(settings.SUPABASE_WARNING or "Supabase server credentials are not configured.",
                            status_code=503, configuration=True)
    if request.app.state.supabase_refresh_status["status"] in ("scheduled", "running"):
        raise HTTPException(status_code=409, detail="A Supabase assessment refresh is already running.")
    clf = _clf(request)
    request.app.state.supabase_refresh_status = {"status": "scheduled"}
    background_tasks.add_task(_refresh_supabase_assessments, request.app, clf, settings.DATABASE_PATH)
    return {"status": "scheduled", "message": "Missing or outdated assessments will be processed in the background."}


@v1.get("/grievances/refresh-assessments/status")
def supabase_assessment_refresh_status(request: Request):
    """Return the latest background assessment refresh state."""
    return request.app.state.supabase_refresh_status


@v1.post("/grievances/supabase/{supabase_id}/assess", response_model=StoredGrievanceOut, responses=ERR)
def assess_supabase_grievance(supabase_id: int, request: Request):
    """Assess one grievance using its current Supabase complaint and resolution remarks."""
    stored = assess_one_supabase_grievance(
        supabase_id, lambda: _clf(request), settings.DATABASE_PATH)
    if stored is None:
        raise HTTPException(status_code=404, detail="Supabase grievance not found.")
    return stored


@v1.get("/grievances/{grievance_id}", response_model=StoredGrievanceOut, responses=ERR)
def get_grievance(grievance_id: str):
    """Read one persisted assessment without invoking the classifier."""
    stored = repository.get_by_id(settings.DATABASE_PATH, grievance_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    return stored


@v1.put("/grievances/{grievance_id}", response_model=StoredGrievanceOut, responses=ERR)
def reassess_grievance(grievance_id: str, body: AssessIn, request: Request):
    """Replace a grievance's current inputs and assessment after new department remarks arrive."""
    if repository.get_by_id(settings.DATABASE_PATH, grievance_id) is None:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    assessment = run_assessment(_clf(request), body)
    stored = repository.update_assessment(settings.DATABASE_PATH, grievance_id, body, assessment)
    if stored is None:
        raise HTTPException(status_code=404, detail="Grievance not found.")
    return stored


@v1.post("/classify", response_model=ClassifyOut, responses=ERR)
def classify(body: ClassifyIn, request: Request):
    texts = [t.strip() for t in body.texts]
    complaint_text = body.complaint_text.strip()
    if any(not t for t in texts):
        raise HTTPException(status_code=422, detail="Empty remark in list.")
    if any(len(t) > settings.MAX_CHARS for t in texts):
        raise HTTPException(status_code=422, detail=f"A remark is longer than {settings.MAX_CHARS} characters.")
    return run_classify(_clf(request), texts, complaint_text)


@v1.post("/extract", response_model=ExtractOut, responses=ERR)
def extract(file: UploadFile = File(...)):
    """Text out of a PDF / scan / image / DOCX / TXT (multipart). Personal numbers are masked. Not stored."""
    data = file.file.read(settings.MAX_UPLOAD_BYTES + 1)
    try:
        info = documents.extract_text(data, file.filename or "")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"filename": file.filename or "", **info}


@v1.get("/samples", include_in_schema=False)
def samples():
    return json.loads((settings.DATA_DIR / "sample_cases.json").read_text(encoding="utf-8"))


@v1.get("/model-card", include_in_schema=False)
def model_card():
    return json.loads((settings.DATA_DIR / "model_card.json").read_text(encoding="utf-8"))


app.include_router(v1)

if settings.UI_ENABLED:
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")
