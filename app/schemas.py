"""Request and response models. These also drive the OpenAPI document (docs/openapi.json) that .NET tooling
such as NSwag or Kiota can generate a typed client from."""
from typing import Literal

from pydantic import BaseModel, Field

from . import settings

Status = Literal["Completed", "In Progress", "Referred", "Unclear", "Pending"]
Category = Literal["Fully Resolved", "Partially Resolved", "Action Initiated", "Pending", "Inconclusive"]


# ------------------------------------------------------------------ requests
class AttachmentIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255, examples=["action_report.pdf"])
    content_base64: str = Field(min_length=1, description="The file bytes, base64-encoded (C#: Convert.ToBase64String)")


class DepartmentIn(BaseModel):
    department: str = Field(min_length=1, max_length=200, examples=["Public Health Wing"])
    role: str | None = Field(default=None, max_length=50, examples=["Lead"], description="Lead or Supporting")
    remarks: str = Field(default="", max_length=settings.MAX_CHARS, examples=["Choked line cleared and flow tested."])
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=settings.MAX_ATTACHMENTS_PER_DEPT,
                                            description="Documents for this department (PDF, scan, image, DOCX, TXT). Read automatically.")
    attachment_text: str | None = Field(default=None, max_length=settings.MAX_TEXT_CHARS,
                                        description="Text already obtained from POST /api/v1/extract. Use this to avoid re-reading files.")


class AssessIn(BaseModel):
    complaint_text: str = Field(default="", max_length=settings.MAX_CHARS,
                                description="Context paired with each department remark and attachment passage.")
    place: str | None = Field(default=None, max_length=500, description="Optional grievance location.")
    records: list[DepartmentIn] = Field(min_length=1, max_length=settings.MAX_DEPARTMENTS)


class GrievanceCreateIn(AssessIn):
    external_id: str | None = Field(
        default=None, min_length=1, max_length=128,
        description="Optional stable ID from the portal. Duplicate submissions return the saved assessment without rerunning the model.",
    )


class ClassifyIn(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=settings.MAX_BATCH)
    complaint_text: str = Field(default="", max_length=settings.MAX_CHARS,
                                description="Optional grievance context for relevance-aware status predictions.")


# ----------------------------------------------------------------- responses
class LanguageInfo(BaseModel):
    script: str
    latin_share: float
    english_ok: bool


class FileReport(BaseModel):
    filename: str
    method: str | None = None
    pages: int = 0
    scanned_pages: int = 0
    chars: int = 0
    truncated: bool = False
    language: LanguageInfo | None = None
    warnings: list[str] = []
    error: str | None = None


class AttachmentSummary(BaseModel):
    files: list[FileReport]
    chars: int
    language: LanguageInfo | None
    used: bool = Field(description="True if the attachment decided this department's status")
    status: Status | None = None
    probability: float | None = None
    relevance_probability: float | None = None
    confident: bool | None = None
    mixed: bool | None = None
    snippet: str | None = Field(default=None, description="Start of the passage that decided the status")
    windows_considered: int | None = None
    issue: str | None = Field(default=None, description="Why the attachment could not be used, if so")


class DepartmentOut(BaseModel):
    department: str
    role: str | None
    status: Status
    status_source: Literal["remark", "attachment", "none"]
    probability: float
    probs: dict[str, float] | None
    relevance_probability: float | None = Field(
        default=None, description="Probability that this remark addresses the supplied complaint.")
    remarks: str
    remarks_empty: bool
    low_certainty: bool
    attachment_referenced: bool
    bare_claim: bool
    conflict: bool
    attachment: AttachmentSummary | None


class AssessOut(BaseModel):
    resolution_score: int | None
    resolution_category: Category
    confidence: float
    needs_review: bool
    evidence: list[str]
    warnings: list[str]
    department_results: list[DepartmentOut]
    complaint_text: str
    model_version: str
    review_threshold: float
    relevance_threshold: float | None = None
    attachment_mode: str
    notes: list[str]
    elapsed_ms: int


class StoredDepartmentIn(BaseModel):
    department: str
    role: str | None
    remarks: str


class StoredGrievanceOut(BaseModel):
    id: str
    external_id: str | None
    complaint_text: str
    place: str | None
    records: list[StoredDepartmentIn]
    assessment: AssessOut | None
    created_at: str
    updated_at: str
    cached: bool = False


class StoredGrievanceListOut(BaseModel):
    items: list[StoredGrievanceOut]
    total: int
    limit: int
    offset: int


class ClassifyItem(BaseModel):
    status: Status
    probability: float
    probs: dict[str, float]
    relevance_probability: float | None = None
    needs_review: bool


class ClassifyOut(BaseModel):
    results: list[ClassifyItem]
    threshold: float
    relevance_threshold: float | None = None
    model_version: str
    elapsed_ms: int


class ExtractOut(BaseModel):
    filename: str
    text: str
    method: str
    pages: int
    scanned_pages: int
    chars: int
    truncated: bool
    language: LanguageInfo
    warnings: list[str]


class ModelInfo(BaseModel):
    version: str
    base_model: str
    ensemble_size: int
    labels: list[str]
    max_len: int
    input_mode: str
    relevance_threshold: float | None = None


class HealthOut(BaseModel):
    model_loaded: bool
    error: str | None
    model: ModelInfo | None
    review_threshold: float
    attachment_mode: str
    attachments_need_review: bool
    capabilities: dict
    auth_required: bool
    model_dir: str | None = None
    supabase_enabled: bool = False
    supabase_source_requested: bool = False
    supabase_warning: str | None = None


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str | None = None
    details: list[dict] | None = None


class ErrorOut(BaseModel):
    error: ErrorBody
