"""Pull Supabase grievances, assess only new or changed inputs, and persist the results."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Callable
from concurrent.futures import ThreadPoolExecutor

from . import repository, settings, supabase
from .classifier import StatusClassifier
from .schemas import AssessIn
from .service import run_assessment

_sync_lock = Lock()
log = logging.getLogger("samadhan")
ASSESSMENT_CHECKPOINT_SIZE = 100


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _source_hash(complaint: str, resolution: str) -> str:
    content = json.dumps([complaint, resolution], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _assessment_key(grievance_id: str, record_id: int) -> str:
    return f"{grievance_id}:{record_id}"


def sync_grievances(get_classifier: Callable[[], StatusClassifier], db_path: Path) -> dict:
    if not settings.SUPABASE_ENABLED:
        raise supabase.SupabaseError(settings.SUPABASE_WARNING or "Supabase server credentials are not configured.",
                                     status_code=503, configuration=True)
    with _sync_lock:
        with ThreadPoolExecutor(max_workers=2) as executor:
            source_future = executor.submit(supabase.fetch_grievances)
            assessment_future = executor.submit(supabase.fetch_assessments)
            source_rows = source_future.result()
            stored_assessments = assessment_future.result()
        cached = {
            str(row["grievance_record_id"]): row
            for row in stored_assessments
            if row.get("grievance_record_id") is not None
        }
        assessed = 0
        reused = 0
        updates = []
        update_rows = []

        def persist_checkpoint() -> None:
            if not updates:
                return
            supabase.save_assessments([
                {**item, "assessed_at": datetime.now(timezone.utc).isoformat()}
                for item in updates
            ])
            checkpoint_assessments = {
                str(item["grievance_record_id"]): item["assessment"]
                for item in updates
            }
            repository.upsert_supabase_grievances(db_path, update_rows, checkpoint_assessments)
            log.info("Supabase assessment checkpoint saved: count=%d", len(updates))
            updates.clear()
            update_rows.clear()

        for row in source_rows:
            if row.get("record_id") is None or row.get("id") is None:
                raise supabase.SupabaseError("A Supabase grievance row has no record_id or id.")
            record_id = int(row["record_id"])
            grievance_id = str(row["id"])
            complaint = _text(row.get("grievance"))
            place = _text(row.get("place")) or None
            resolution = _text(row.get("resolution"))
            if (len(complaint) > settings.MAX_CHARS or len(resolution) > settings.MAX_CHARS or
                    (place is not None and len(place) > 500)):
                raise supabase.SupabaseError("A Supabase row exceeds the configured complaint, action, or place length limit.")
            source_hash = _source_hash(complaint, resolution)
            body = AssessIn(
                complaint_text=complaint,
                place=place,
                records=[{"department": "Department action", "role": "Lead", "remarks": resolution}],
            )
            previous = cached.get(str(record_id))
            if previous and previous.get("source_hash") == source_hash and isinstance(previous.get("assessment"), dict):
                assessment = previous["assessment"]
                reused += 1
            else:
                assessment = run_assessment(get_classifier(), body)
                assessment_key = (
                    str(previous["grievance_id"])
                    if previous and previous.get("grievance_id") is not None
                    else _assessment_key(grievance_id, record_id)
                )
                cached[str(record_id)] = {
                    "grievance_id": assessment_key,
                    "grievance_record_id": record_id,
                    "source_hash": source_hash,
                    "assessment": assessment,
                }
                updates.append({
                    "grievance_id": assessment_key,
                    "grievance_record_id": record_id,
                    "source_hash": source_hash,
                    "assessment": assessment,
                })
                update_rows.append(_normalized_row(row))
                assessed += 1
                if len(updates) == ASSESSMENT_CHECKPOINT_SIZE:
                    persist_checkpoint()
        persist_checkpoint()
        repository.upsert_supabase_grievances(
            db_path,
            [_normalized_row(row) for row in source_rows],
            {key: value["assessment"] for key, value in cached.items() if isinstance(value.get("assessment"), dict)},
        )
        return {"source_count": len(source_rows), "assessed": assessed, "reused": reused}


def _normalized_row(row: dict) -> dict:
    return {
        "record_id": row["record_id"],
        "id": row["id"],
        "complaint_text": _text(row.get("grievance")),
        "place": _text(row.get("place")) or None,
        "resolution": _text(row.get("resolution")),
    }


def assess_supabase_grievance(grievance_id: int, get_classifier: Callable[[], StatusClassifier],
                              db_path: Path) -> dict | None:
    """Assess one selected Supabase grievance, reusing a current saved result when available."""
    if not settings.SUPABASE_ENABLED:
        raise supabase.SupabaseError(settings.SUPABASE_WARNING or "Supabase server credentials are not configured.",
                                     status_code=503, configuration=True)
    with _sync_lock:
        row = supabase.fetch_grievance_by_id(grievance_id)
        if row is None:
            return None
        if row.get("record_id") is None or row.get("id") is None:
            raise supabase.SupabaseError("A Supabase grievance row has no record_id or id.")
        normalized = _normalized_row(row)
        if (len(normalized["complaint_text"]) > settings.MAX_CHARS
                or len(normalized["resolution"]) > settings.MAX_CHARS
                or (normalized["place"] is not None and len(normalized["place"]) > 500)):
            raise supabase.SupabaseError(
                "A Supabase row exceeds the configured complaint, action, or place length limit.")
        record_id = int(normalized["record_id"])
        source_hash = _source_hash(normalized["complaint_text"], normalized["resolution"])
        previous = supabase.fetch_assessment_by_record_id(record_id)
        cached = bool(
            previous
            and previous.get("source_hash") == source_hash
            and isinstance(previous.get("assessment"), dict)
        )
        if cached:
            assessment = previous["assessment"]
        else:
            body = AssessIn(
                complaint_text=normalized["complaint_text"],
                place=normalized["place"],
                records=[{"department": "Department action", "role": "Lead",
                          "remarks": normalized["resolution"]}],
            )
            assessment = run_assessment(get_classifier(), body)
            supabase.save_assessments([{
                "grievance_id": (
                    str(previous["grievance_id"])
                    if previous and previous.get("grievance_id") is not None
                    else _assessment_key(str(normalized["id"]), record_id)
                ),
                "grievance_record_id": record_id,
                "source_hash": source_hash,
                "assessment": assessment,
                "assessed_at": datetime.now(timezone.utc).isoformat(),
            }])
        repository.upsert_supabase_grievances(
            db_path, [normalized], {str(record_id): assessment})
        stored = repository.get_by_external_id(db_path, f"supabase:{normalized['id']}")
        if stored is None:
            raise RuntimeError("The assessed Supabase grievance was not saved to local storage.")
        stored["cached"] = cached
        return stored


def load_supabase_grievances(db_path: Path) -> dict:
    """Hydrate the dashboard from source rows and saved assessments without running the model."""
    if not settings.SUPABASE_ENABLED:
        raise supabase.SupabaseError(settings.SUPABASE_WARNING or "Supabase server credentials are not configured.",
                                     status_code=503, configuration=True)
    with _sync_lock:
        with ThreadPoolExecutor(max_workers=2) as executor:
            source_future = executor.submit(supabase.fetch_grievances)
            assessment_future = executor.submit(supabase.fetch_assessments)
            source_rows = source_future.result()
            stored_assessments = assessment_future.result()
        cached = {
            str(row["grievance_record_id"]): row["assessment"]
            for row in stored_assessments
            if row.get("grievance_record_id") is not None and isinstance(row.get("assessment"), dict)
        }
        normalized_rows = []
        for row in source_rows:
            if row.get("record_id") is None or row.get("id") is None:
                raise supabase.SupabaseError("A Supabase grievance row has no record_id or id.")
            normalized = _normalized_row(row)
            if (len(normalized["complaint_text"]) > settings.MAX_CHARS
                    or len(normalized["resolution"]) > settings.MAX_CHARS
                    or (normalized["place"] is not None and len(normalized["place"]) > 500)):
                raise supabase.SupabaseError(
                    "A Supabase row exceeds the configured complaint, action, or place length limit.")
            normalized_rows.append(normalized)
        repository.upsert_supabase_grievances(db_path, normalized_rows, cached)
        log.info("Supabase dashboard data loaded: grievances=%d saved_assessments=%d",
                 len(normalized_rows), len(cached))
        return {"source_count": len(normalized_rows), "saved_assessments": len(cached)}
