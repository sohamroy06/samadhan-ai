"""
main.py - thin HTTP wrapper around GrievancePredictor.

Run from the samadhan-ai folder:
    pip install fastapi uvicorn
    python backend/main.py
Then open http://127.0.0.1:8000/docs to try it in the browser.

All assessment logic lives in predictor.py / combine.py. This file only does HTTP,
input validation, and loading the model once at start-up.
"""

from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from importlib.util import find_spec
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from attachments import MAX_BYTES, MAX_CHARS, capabilities, extract_text
from predictor import GrievancePredictor


class AttachmentIn(BaseModel):
    filename: str = Field(min_length=1, examples=["reply.pdf"])
    content_base64: str = Field(min_length=1, description="The file's bytes, base64-encoded")


class DepartmentRecord(BaseModel):
    department: str = Field(min_length=1, examples=["Public Health Wing"])
    role: str | None = Field(default=None, examples=["Lead"])
    remarks: str = Field(default="", examples=["Choked line cleared and flow tested."])
    attachment_text: str | None = Field(default=None, description="Text from POST /extract, if the remark refers to a document")
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=3,
                                            description="Optional documents (PDF, image, DOCX, TXT). Read automatically when present.")


class AssessRequest(BaseModel):
    complaint_text: str = Field(min_length=1)
    records: list[DepartmentRecord] = Field(min_length=1)
    use_signals: bool = Field(default=False, description="Also run the optional three-model relevance/coverage/NLI signals (slower)")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.predictor = GrievancePredictor()   # loads the model once
    yield


app = FastAPI(title="SAMADHAN grievance-resolution assessment (prototype)", lifespan=lifespan)

# Local frontend dev servers (Vite / CRA). Tighten or remove for any real deployment.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173",
                   "http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)


STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/portal", include_in_schema=False)
def portal():
    return FileResponse(STATIC_DIR / "portal.html")


@app.get("/health")
def health(request: Request):
    p: GrievancePredictor = request.app.state.predictor
    return {"status": "ok", "model_version": p.model_version, "labels": p.labels,
            "attachments": capabilities(),
            "signals": p.evidence.available() if p.evidence else "loaded on first use_signals request"}


@app.post("/assess")
def assess_grievance(body: AssessRequest, request: Request):
    p: GrievancePredictor = request.app.state.predictor
    records, reports = [], []
    for r in body.records:
        rec = r.model_dump(exclude={"attachments"})
        texts = []
        for att in r.attachments:                      # no attachments -> this loop does nothing
            try:
                info = extract_text(base64.b64decode(att.content_base64, validate=True), att.filename)
            except ValueError as exc:                  # includes bad base64
                reports.append({"department": r.department, "filename": att.filename, "error": str(exc)})
                continue
            reports.append({"department": r.department, "filename": att.filename, "method": info["method"],
                            "pages": info["pages"], "chars": info["chars"], "warnings": info["warnings"]})
            if info["text"]:
                texts.append(info["text"])
        if texts:
            rec["attachment_text"] = "\n".join(filter(None, [rec.get("attachment_text") or "", *texts]))[:MAX_CHARS]
        records.append(rec)
    try:
        result = p.predict(body.complaint_text, records, use_signals=body.use_signals)
        result["attachment_reports"] = reports
        return result
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


# File upload needs the optional python-multipart package; without it only this route is skipped.
if find_spec("python_multipart") or find_spec("multipart"):
    from fastapi import File, UploadFile

    @app.post("/extract")
    async def extract(file: UploadFile = File(...)):
        """Extract text from a PDF / image / DOCX / TXT. Content is not stored or logged."""
        data = await file.read(MAX_BYTES + 1)
        try:
            return extract_text(data, file.filename or "")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)