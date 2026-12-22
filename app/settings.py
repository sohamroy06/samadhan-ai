"""All configuration in one place. Override with environment variables."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
load_dotenv(ROOT / ".env")


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, "") or default)


def _flag(name: str, default: bool) -> bool:
    v = os.getenv(name)
    return default if v is None or v == "" else v.strip().lower() in ("1", "true", "yes", "on")


# ---- model
MODEL_DIR = Path(os.getenv("SAMADHAN_MODEL_DIR") or ROOT / "models" / "status_onnx")
N_MODELS = _int("SAMADHAN_N_MODELS", 0) or None      # use only the first N ensemble members (faster)
THREADS = _int("SAMADHAN_THREADS", 0)                # 0 = let onnxruntime decide

# A status prediction below this probability is routed to a human. Historical calibration applies to the
# previous standalone status model; this threshold has not yet been calibrated for the deployed pair model.
REVIEW_THRESHOLD = float(os.getenv("SAMADHAN_REVIEW_THRESHOLD") or 0.80)

# ---- security / serving
API_KEY = os.getenv("SAMADHAN_API_KEY") or None      # if set, every /api/v1 call must send header X-API-Key
UI_ENABLED = _flag("SAMADHAN_UI", True)              # demo web page at "/". Set 0 in production.
MAX_BODY_BYTES = _int("SAMADHAN_MAX_BODY_MB", 50) * 1024 * 1024
DATABASE_PATH = Path(os.getenv("SAMADHAN_DB_PATH") or DATA_DIR / "samadhan.sqlite3")

# Supabase data access is server-side and must use a secret key protected by the service environment.
SUPABASE_URL = os.getenv("SUPABASE_URL") or None
SUPABASE_SECRET_KEY = os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY") or None
SUPABASE_PUBLISHABLE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY") or None
SUPABASE_SOURCE_REQUESTED = bool(SUPABASE_URL)
SUPABASE_ENABLED = bool(SUPABASE_URL and SUPABASE_SECRET_KEY)
SUPABASE_WARNING = (
    "Supabase is configured with a URL but no server secret key. Set SUPABASE_SECRET_KEY in .env; "
    "do not use a publishable key for server-side grievance access."
    if SUPABASE_SOURCE_REQUESTED and not SUPABASE_SECRET_KEY else None
)
SUPABASE_TABLE = os.getenv("SUPABASE_TABLE") or "grievances"
SUPABASE_ASSESSMENTS_TABLE = os.getenv("SUPABASE_ASSESSMENTS_TABLE") or "grievance_assessments"
SUPABASE_TIMEOUT_SECONDS = _int("SUPABASE_TIMEOUT_SECONDS", 20)
SUPABASE_PAGE_SIZE = _int("SUPABASE_PAGE_SIZE", 1000)

# ---- request limits
MAX_BATCH = 500            # remarks per /classify call
MAX_CHARS = 5000           # characters per remark
MAX_DEPARTMENTS = 20
MAX_ATTACHMENTS_PER_DEPT = 3

# ---- attachments
# "off"    : attachments are ignored for the status.
# "assist" : text is extracted, paired with the complaint, and used ONLY when the remark is weak (unclear,
#            low confidence, irrelevant, or just "report attached"). Remark and attachment disagreeing is flagged.
ATTACHMENT_MODE = (os.getenv("SAMADHAN_ATTACHMENT_MODE") or "assist").lower()
# Until accuracy on real NIC documents is measured (scripts/eval_attachments.py), anything decided from an
# attachment is sent to a human.
ATTACHMENT_REVIEW = _flag("SAMADHAN_ATTACHMENT_REVIEW", True)

MAX_UPLOAD_BYTES = _int("SAMADHAN_MAX_UPLOAD_MB", 10) * 1024 * 1024
PDF_MAX_PAGES = _int("SAMADHAN_PDF_MAX_PAGES", 30)    # pages read per PDF
OCR_MAX_PAGES = _int("SAMADHAN_OCR_MAX_PAGES", 10)    # scanned pages OCR'd per file (OCR is slow)
MAX_TEXT_CHARS = 20_000
OCR_CONCURRENCY = _int("SAMADHAN_OCR_CONCURRENCY", 2)
OCR_TIMEOUT_S = _int("SAMADHAN_OCR_TIMEOUT", 60)      # per page
OCR_LANGS = os.getenv("SAMADHAN_OCR_LANGS") or "eng+hin+pan"   # only the installed ones are used
TESSERACT_CMD = os.getenv("TESSERACT_CMD") or None
