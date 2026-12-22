"""Minimal Supabase REST access for the configured grievance and assessment tables."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from . import settings

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SupabaseError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 502, configuration: bool = False,
                 remote_code: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.configuration = configuration
        self.remote_code = remote_code


def _http_error_message(status_code: int, body: bytes) -> tuple[str, str | None]:
    remote_code = None
    remote_message = ""
    try:
        detail = json.loads(body)
        if isinstance(detail, dict):
            candidate = detail.get("code")
            remote_message = detail.get("message") if isinstance(detail.get("message"), str) else ""
            if isinstance(candidate, str) and re.fullmatch(r"[A-Z0-9]{5,8}", candidate):
                remote_code = candidate
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass

    if remote_code == "42703":
        missing_column = re.search(
            r'\bcolumn\s+((?:"?[A-Za-z_][A-Za-z0-9_]*"?)(?:\.(?:"?[A-Za-z_][A-Za-z0-9_]*"?))?)\s+does not exist\b',
            remote_message,
            re.IGNORECASE,
        )
        column = missing_column.group(1).replace('"', "") if missing_column else None
        target = f" `{column}`" if column else ""
        return f"Supabase reports missing column{target}. Verify the configured source and assessment table schemas (SQLSTATE 42703).", remote_code

    messages = {
        "PGRST204": "A requested column is missing from the Supabase API schema. Verify the source and assessment table columns.",
        "PGRST205": "A configured Supabase table is missing from the public schema or API schema cache.",
        "22P02": "Supabase rejected a value because its column type does not match. Check that grievance_id is text and assessment is jsonb.",
        "23502": "A required Supabase assessment-table column is missing or has no default.",
        "42501": "Supabase denied access. Check the server secret key and table permissions.",
    }
    if remote_code in messages:
        return f"{messages[remote_code]} (Supabase error code {remote_code}).", remote_code
    suffix = f" (Supabase error code {remote_code})" if remote_code else ""
    return f"Supabase returned HTTP {status_code}{suffix}. Verify the table schema and access policies.", remote_code


def _validate_identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise SupabaseError("Supabase table and column names must be simple SQL identifiers.",
                            status_code=503, configuration=True)
    return value


def _validate_select_field(value: str) -> str:
    parts = value.split(":")
    if len(parts) > 2 or any(not _IDENTIFIER.fullmatch(part) for part in parts):
        raise SupabaseError("Supabase selected fields must be simple column names or safe aliases.",
                            status_code=503, configuration=True)
    return value


def _request(table: str, method: str, params: dict[str, str], payload: dict | list[dict] | None = None) -> object:
    if not settings.SUPABASE_ENABLED:
        raise SupabaseError(settings.SUPABASE_WARNING or "Supabase server credentials are not configured.",
                            status_code=503, configuration=True)
    table = _validate_identifier(table)
    base_url = (settings.SUPABASE_URL or "").rstrip("/")
    if not base_url.startswith("https://"):
        raise SupabaseError("SUPABASE_URL must be an HTTPS project URL.", status_code=503, configuration=True)
    url = f"{base_url}/rest/v1/{quote(table, safe='')}?{urlencode(params)}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    secret_key = settings.SUPABASE_SECRET_KEY or ""
    headers = {"apikey": secret_key, "Accept": "application/json"}
    if secret_key.count(".") == 2:
        headers["Authorization"] = f"Bearer {secret_key}"
    if data is not None:
        headers["Content-Type"] = "application/json"
        headers["Prefer"] = "resolution=merge-duplicates,return=minimal"
    request = Request(url, data=data, headers=headers, method=method)
    payload_fields = payload[0] if isinstance(payload, list) and payload else payload
    fields = params.get("select") or ",".join(payload_fields or {})
    try:
        with urlopen(request, timeout=settings.SUPABASE_TIMEOUT_SECONDS) as response:
            response_body = response.read()
    except HTTPError as exc:
        message, remote_code = _http_error_message(exc.code, exc.read())
        raise SupabaseError(f"Supabase {method} on table `{table}` using fields `{fields}` failed: {message}",
                            status_code=502, remote_code=remote_code) from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise SupabaseError("Could not reach Supabase. Check the URL and network connection.") from exc
    if not response_body:
        return None
    try:
        return json.loads(response_body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SupabaseError("Supabase returned an invalid JSON response.") from exc


def _fetch_all(table: str, columns: list[str], order_by: str | None = None) -> list[dict]:
    for column in columns:
        _validate_select_field(column)
    page_size = settings.SUPABASE_PAGE_SIZE
    if page_size < 1 or page_size > 1000:
        raise SupabaseError("SUPABASE_PAGE_SIZE must be between 1 and 1000.",
                            status_code=503, configuration=True)
    rows: list[dict] = []
    offset = 0
    while True:
        params = {"select": ",".join(columns), "limit": str(page_size), "offset": str(offset)}
        if order_by:
            params["order"] = f"{_validate_identifier(order_by)}.asc"
        page = _request(table, "GET", params)
        if not isinstance(page, list) or any(not isinstance(row, dict) for row in page):
            raise SupabaseError("Supabase returned an unexpected table response.")
        rows.extend(page)
        if len(page) < page_size:
            return rows
        offset += len(page)


def fetch_grievances() -> list[dict]:
    columns = ["record_id", "id", "grievance", "place", "resolution:resolution_remarks"]
    return _fetch_all(settings.SUPABASE_TABLE, columns, order_by="record_id")


def fetch_assessments() -> list[dict]:
    return _fetch_all(
        settings.SUPABASE_ASSESSMENTS_TABLE,
        ["grievance_id", "grievance_record_id", "source_hash", "assessment"],
        order_by="grievance_record_id",
    )


def _fetch_one(table: str, columns: list[str], filters: dict[str, str]) -> dict | None:
    for column in columns:
        _validate_select_field(column)
    result = _request(table, "GET", {"select": ",".join(columns), **filters, "limit": "2"})
    if not isinstance(result, list) or any(not isinstance(row, dict) for row in result):
        raise SupabaseError("Supabase returned an unexpected table response.")
    if len(result) > 1:
        raise SupabaseError("Supabase returned multiple rows for a unique grievance key.")
    return result[0] if result else None


def fetch_grievance_by_id(grievance_id: int) -> dict | None:
    return _fetch_one(
        settings.SUPABASE_TABLE,
        ["record_id", "id", "grievance", "place", "resolution:resolution_remarks"],
        {"id": f"eq.{grievance_id}"},
    )


def fetch_assessment_by_record_id(record_id: int) -> dict | None:
    return _fetch_one(
        settings.SUPABASE_ASSESSMENTS_TABLE,
        ["grievance_id", "grievance_record_id", "source_hash", "assessment"],
        {"grievance_record_id": f"eq.{record_id}"},
    )


def save_assessments(rows: list[dict]) -> None:
    if not rows:
        return
    batch_size = settings.SUPABASE_PAGE_SIZE
    if batch_size < 1 or batch_size > 1000:
        raise SupabaseError("SUPABASE_PAGE_SIZE must be between 1 and 1000.",
                            status_code=503, configuration=True)
    for start in range(0, len(rows), batch_size):
        _request(
            settings.SUPABASE_ASSESSMENTS_TABLE,
            "POST",
            {"on_conflict": "grievance_id"},
            rows[start:start + batch_size],
        )


def save_assessment(grievance_id: str, grievance_record_id: int, source_hash: str, assessment: dict) -> None:
    save_assessments([{
        "grievance_id": grievance_id,
        "grievance_record_id": grievance_record_id,
        "source_hash": source_hash,
        "assessment": assessment,
        "assessed_at": datetime.now(timezone.utc).isoformat(),
    }])
