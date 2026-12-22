"""SQLite persistence for grievance inputs and their completed assessments."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock, RLock
from typing import Generator

from .schemas import AssessIn


_external_id_locks: dict[str, tuple[Lock, int]] = {}
_external_id_locks_guard = RLock()


@contextmanager
def external_id_lock(external_id: str | None) -> Generator[None, None, None]:
    if not external_id:
        yield
        return
    with _external_id_locks_guard:
        entry = _external_id_locks.get(external_id)
        lock, users = entry if entry else (Lock(), 0)
        _external_id_locks[external_id] = (lock, users + 1)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _external_id_locks_guard:
            current_lock, users = _external_id_locks[external_id]
            if users == 1:
                del _external_id_locks[external_id]
            else:
                _external_id_locks[external_id] = (current_lock, users - 1)


@contextmanager
def _connect(path: Path) -> Generator[sqlite3.Connection, None, None]:
    connection = sqlite3.connect(str(path), timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def initialize(path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _connect(path) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS grievances (
                id TEXT PRIMARY KEY,
                external_id TEXT UNIQUE,
                complaint_text TEXT NOT NULL,
                place TEXT,
                records_json TEXT NOT NULL,
                assessment_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_grievances_created
                ON grievances(created_at DESC, id DESC);
            """
        )
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(grievances)")}
        if "place" not in columns:
            connection.execute("ALTER TABLE grievances ADD COLUMN place TEXT")


def _decode(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "external_id": row["external_id"],
        "complaint_text": row["complaint_text"],
        "place": row["place"],
        "records": json.loads(row["records_json"]),
        "assessment": json.loads(row["assessment_json"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "cached": False,
    }


def get_by_id(path: Path, grievance_id: str) -> dict | None:
    with _connect(path) as connection:
        row = connection.execute("SELECT * FROM grievances WHERE id = ?", (grievance_id,)).fetchone()
    return _decode(row) if row else None


def get_by_external_id(path: Path, external_id: str) -> dict | None:
    with _connect(path) as connection:
        row = connection.execute("SELECT * FROM grievances WHERE external_id = ?", (external_id,)).fetchone()
    return _decode(row) if row else None


def list_grievances(path: Path, limit: int, offset: int) -> dict:
    with _connect(path) as connection:
        total = connection.execute("SELECT COUNT(*) FROM grievances").fetchone()[0]
        rows = connection.execute(
            "SELECT * FROM grievances ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    return {"items": [_decode(row) for row in rows], "total": total, "limit": limit, "offset": offset}


def _stored_records(body: AssessIn) -> list[dict]:
    return [
        {"department": record.department.strip(), "role": record.role, "remarks": record.remarks.strip()}
        for record in body.records
    ]


def save_assessment(path: Path, external_id: str | None, body: AssessIn, assessment: dict) -> tuple[dict, bool]:
    grievance_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    records_json = json.dumps(_stored_records(body), ensure_ascii=False)
    assessment_json = json.dumps(assessment, ensure_ascii=False, allow_nan=False)
    try:
        with _connect(path) as connection, connection:
            connection.execute(
                """INSERT INTO grievances
                   (id, external_id, complaint_text, place, records_json, assessment_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (grievance_id, external_id, body.complaint_text.strip(), body.place, records_json,
                 assessment_json, now, now),
            )
    except sqlite3.IntegrityError:
        if external_id:
            existing = get_by_external_id(path, external_id)
            if existing:
                existing["cached"] = True
                return existing, True
        raise
    stored = get_by_id(path, grievance_id)
    if stored is None:
        raise RuntimeError(f"Grievance {grievance_id} was inserted but could not be read back.")
    return stored, False


def update_assessment(path: Path, grievance_id: str, body: AssessIn, assessment: dict) -> dict | None:
    now = datetime.now(timezone.utc).isoformat()
    records_json = json.dumps(_stored_records(body), ensure_ascii=False)
    assessment_json = json.dumps(assessment, ensure_ascii=False, allow_nan=False)
    with _connect(path) as connection, connection:
        cursor = connection.execute(
            """UPDATE grievances
               SET complaint_text = ?, place = ?, records_json = ?, assessment_json = ?, updated_at = ?
               WHERE id = ?""",
            (body.complaint_text.strip(), body.place, records_json, assessment_json, now, grievance_id),
        )
        if cursor.rowcount == 0:
            return None
    return get_by_id(path, grievance_id)


def upsert_supabase_assessment(path: Path, source_id: str, body: AssessIn, assessment: dict) -> dict:
    external_id = f"supabase:{source_id}"
    existing = get_by_external_id(path, external_id)
    if existing:
        updated = update_assessment(path, existing["id"], body, assessment)
        if updated is not None:
            return updated
    stored, _ = save_assessment(path, external_id, body, assessment)
    return stored


def upsert_supabase_grievances(path: Path, rows: list[dict], assessments: dict[str, dict]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    values = []
    for row in rows:
        record_key = str(row["record_id"])
        source_id = str(row["id"])
        external_id = f"supabase:{source_id}"
        body = AssessIn(
            complaint_text=row["complaint_text"],
            place=row["place"],
            records=[{"department": "Department action", "role": "Lead", "remarks": row["resolution"]}],
        )
        values.append((
            str(uuid.uuid4()),
            external_id,
            body.complaint_text,
            body.place,
            json.dumps(_stored_records(body), ensure_ascii=False),
            json.dumps(assessments.get(record_key), ensure_ascii=False, allow_nan=False),
            now,
            now,
        ))
    with _connect(path) as connection, connection:
        connection.executemany(
            """INSERT INTO grievances
               (id, external_id, complaint_text, place, records_json, assessment_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(external_id) DO UPDATE SET
                   complaint_text = excluded.complaint_text,
                   place = excluded.place,
                   records_json = excluded.records_json,
                   assessment_json = excluded.assessment_json,
                   updated_at = excluded.updated_at
               WHERE grievances.complaint_text IS NOT excluded.complaint_text
                  OR grievances.place IS NOT excluded.place
                  OR grievances.records_json IS NOT excluded.records_json
                  OR grievances.assessment_json IS NOT excluded.assessment_json""",
            values,
        )
