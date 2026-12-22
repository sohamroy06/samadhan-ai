import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))

from fake_model import build   # noqa: E402

_dir = Path(tempfile.mkdtemp()) / "status_onnx"
build(_dir)
os.environ["SAMADHAN_MODEL_DIR"] = str(_dir)     # must be set before app.settings is imported
os.environ["SAMADHAN_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "samadhan.sqlite3")
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SECRET_KEY"] = ""
os.environ["SUPABASE_SERVICE_ROLE_KEY"] = ""
