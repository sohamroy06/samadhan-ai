import sqlite3
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.error import HTTPError

import pytest
from app import repository, settings, supabase, supabase_sync
from stub import StubClassifier


def test_existing_sqlite_database_adds_place_column(tmp_path: Path):
    database = tmp_path / "existing.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            """CREATE TABLE grievances (
                id TEXT PRIMARY KEY,
                external_id TEXT UNIQUE,
                complaint_text TEXT NOT NULL,
                records_json TEXT NOT NULL,
                assessment_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )

    repository.initialize(database)

    with sqlite3.connect(database) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(grievances)")}
    assert "place" in columns


def test_supabase_rest_uses_server_secret_key(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def read(self):
            return b'[{"record_id":1,"id":1,"grievance":"Complaint","place":"Town","resolution":"Work done"}]'

    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return Response()

    monkeypatch.setattr(settings, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(settings, "SUPABASE_SECRET_KEY", "server-only-test-key")
    monkeypatch.setattr(settings, "SUPABASE_PUBLISHABLE_KEY", "public-test-key")
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    monkeypatch.setattr(supabase, "urlopen", fake_urlopen)

    result = supabase.fetch_grievances()
    request, timeout = requests[0]
    headers = {name.lower(): value for name, value in request.header_items()}
    select = parse_qs(urlsplit(request.full_url).query)["select"][0]

    assert result[0]["grievance"] == "Complaint"
    assert select == "record_id,id,grievance,place,resolution:resolution_remarks"
    assert headers["apikey"] == "server-only-test-key"
    assert "authorization" not in headers
    assert "public-test-key" not in str(request.headers)
    assert timeout == settings.SUPABASE_TIMEOUT_SECONDS

    monkeypatch.setattr(settings, "SUPABASE_SECRET_KEY", "legacy.service-role.jwt")
    supabase.fetch_grievances()
    legacy_headers = {name.lower(): value for name, value in requests[1][0].header_items()}
    assert legacy_headers["authorization"] == "Bearer legacy.service-role.jwt"


def test_supabase_error_reports_safe_code_without_remote_payload(monkeypatch):
    def rejected_request(request, timeout):
        body = b'{"code":"PGRST204","message":"private row content should not be exposed"}'
        raise HTTPError(request.full_url, 400, "Bad Request", None, BytesIO(body))

    monkeypatch.setattr(settings, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(settings, "SUPABASE_SECRET_KEY", "server-only-test-key")
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    monkeypatch.setattr(supabase, "urlopen", rejected_request)

    with pytest.raises(supabase.SupabaseError) as error:
        supabase.fetch_grievances()

    assert error.value.remote_code == "PGRST204"
    assert "PGRST204" in str(error.value)
    assert "private row content" not in str(error.value)


def test_undefined_column_error_identifies_column_without_echoing_payload(monkeypatch):
    def rejected_request(request, timeout):
        body = (
            b'{"code":"42703","message":"column grievance_assessments.assessed_at does not exist",'
            b'"details":"must not be shown"}'
        )
        raise HTTPError(request.full_url, 400, "Bad Request", None, BytesIO(body))

    monkeypatch.setattr(settings, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(settings, "SUPABASE_SECRET_KEY", "server-only-test-key")
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    monkeypatch.setattr(supabase, "urlopen", rejected_request)

    with pytest.raises(supabase.SupabaseError) as error:
        supabase.save_assessment("42", 420, "hash", {})

    assert error.value.remote_code == "42703"
    assert "grievance_assessments.assessed_at" in str(error.value)
    assert "must not be shown" not in str(error.value)


def test_supabase_sync_assesses_new_and_changed_rows_once(tmp_path: Path, monkeypatch):
    database = tmp_path / "grievances.sqlite3"
    repository.initialize(database)
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    rows = [{"record_id": 141, "id": 41, "grievance": "Streetlight is broken.", "place": "Market Road",
             "resolution": "The light was replaced and checked."}]
    remote_results = {}
    assessment_calls = []

    monkeypatch.setattr(supabase, "fetch_grievances", lambda: rows)
    monkeypatch.setattr(supabase, "fetch_assessments", lambda: list(remote_results.values()))
    written_batches = []

    def save_result(row):
        remote_results[row["grievance_id"]] = {
            "grievance_id": row["grievance_id"],
            "grievance_record_id": row["grievance_record_id"],
            "source_hash": row["source_hash"],
            "assessment": row["assessment"],
        }

    def assess(_classifier, body):
        assessment_calls.append(body)
        return {"resolution_score": len(assessment_calls), "resolution_category": "Partially Resolved"}

    def save_batch(updates):
        written_batches.append(updates)
        for row in updates:
            save_result(row)

    monkeypatch.setattr(supabase, "save_assessments", save_batch)
    monkeypatch.setattr(supabase_sync, "run_assessment", assess)
    classifier = StubClassifier()

    first = supabase_sync.sync_grievances(lambda: classifier, database)
    second = supabase_sync.sync_grievances(lambda: classifier, database)
    stored = repository.get_by_external_id(database, "supabase:41")

    assert first == {"source_count": 1, "assessed": 1, "reused": 0}
    assert second == {"source_count": 1, "assessed": 0, "reused": 1}
    assert len(assessment_calls) == 1
    nonempty_batches = [batch for batch in written_batches if batch]
    assert len(nonempty_batches) == 1
    assert nonempty_batches[0][0]["grievance_record_id"] == 141
    assert assessment_calls[0].complaint_text == "Streetlight is broken."
    assert assessment_calls[0].records[0].remarks == "The light was replaced and checked."
    assert stored["place"] == "Market Road"

    rows[0]["resolution"] = "Repair is still pending."
    changed = supabase_sync.sync_grievances(lambda: classifier, database)
    assert changed == {"source_count": 1, "assessed": 1, "reused": 0}
    assert len(assessment_calls) == 2
    assert repository.get_by_external_id(database, "supabase:41")["records"][0]["remarks"] == "Repair is still pending."


def test_supabase_sync_persists_every_100_completed_assessments(tmp_path: Path, monkeypatch):
    database = tmp_path / "grievances.sqlite3"
    repository.initialize(database)
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    rows = [{
        "record_id": index,
        "id": index + 1000,
        "grievance": f"Complaint {index}",
        "place": None,
        "resolution": f"Action {index}",
    } for index in range(205)]
    saved_assessments = {}
    saved_batches = []
    model_calls = 0
    classifier = StubClassifier()

    monkeypatch.setattr(supabase, "fetch_grievances", lambda: rows)
    monkeypatch.setattr(supabase, "fetch_assessments", lambda: list(saved_assessments.values()))

    def save_batch(batch):
        saved_batches.append(list(batch))
        for item in batch:
            saved_assessments[str(item["grievance_record_id"])] = item

    def assess(_classifier, _body):
        nonlocal model_calls
        model_calls += 1
        if model_calls == 101:
            assert [len(batch) for batch in saved_batches] == [100]
            assert repository.list_grievances(database, 200, 0)["total"] == 100
        return {"resolution_score": model_calls, "resolution_category": "Partially Resolved"}

    monkeypatch.setattr(supabase, "save_assessments", save_batch)
    monkeypatch.setattr(supabase_sync, "run_assessment", assess)

    result = supabase_sync.sync_grievances(lambda: classifier, database)

    assert result == {"source_count": 205, "assessed": 205, "reused": 0}
    assert [len(batch) for batch in saved_batches] == [100, 100, 5]
    assert repository.list_grievances(database, 300, 0)["total"] == 205


def test_supabase_sync_uses_unique_assessment_keys_for_duplicate_public_ids(tmp_path: Path, monkeypatch):
    database = tmp_path / "grievances.sqlite3"
    repository.initialize(database)
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    rows = [
        {"record_id": 901, "id": 77, "grievance": "Complaint A", "place": None, "resolution": "Action A"},
        {"record_id": 902, "id": 77, "grievance": "Complaint B", "place": None, "resolution": "Action B"},
    ]
    remote_assessments = [{
        "grievance_id": "77",
        "grievance_record_id": 901,
        "source_hash": "outdated",
        "assessment": {"resolution_score": 50},
    }]
    assessment_writes = []
    monkeypatch.setattr(supabase, "fetch_grievances", lambda: rows)
    monkeypatch.setattr(supabase, "fetch_assessments", lambda: remote_assessments)

    def save_batch(updates):
        assessment_writes.extend(updates)

    monkeypatch.setattr(supabase, "save_assessments", save_batch)
    monkeypatch.setattr(
        supabase_sync, "run_assessment",
        lambda _classifier, body: {"resolution_score": len(body.complaint_text)},
    )

    result = supabase_sync.sync_grievances(lambda: StubClassifier(), database)

    assert result == {"source_count": 2, "assessed": 2, "reused": 0}
    assert {row["grievance_id"] for row in assessment_writes} == {"77", "77:902"}
    assert {row["grievance_record_id"] for row in assessment_writes} == {901, 902}


def test_dashboard_hydration_uses_record_fk_and_does_not_infer(tmp_path: Path, monkeypatch):
    database = tmp_path / "grievances.sqlite3"
    repository.initialize(database)
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    monkeypatch.setattr(supabase, "fetch_grievances", lambda: [{
        "record_id": 801, "id": 55, "grievance": "Complaint", "place": None, "resolution": "Recorded action"
    }])
    saved_assessment = {"resolution_category": "Fully Resolved"}
    monkeypatch.setattr(supabase, "fetch_assessments", lambda: [{
        "grievance_id": "not-the-source-id",
        "grievance_record_id": 801,
        "source_hash": "old-hash",
        "assessment": saved_assessment,
    }])
    monkeypatch.setattr(supabase_sync, "run_assessment", lambda *_: pytest.fail("dashboard load ran inference"))

    result = supabase_sync.load_supabase_grievances(database)
    stored = repository.get_by_external_id(database, "supabase:55")

    assert result == {"source_count": 1, "saved_assessments": 1}
    assert stored["assessment"] == saved_assessment
    assert stored["records"][0]["remarks"] == "Recorded action"


def test_dashboard_hydration_keeps_unassessed_grievance_without_model_run(tmp_path: Path, monkeypatch):
    database = tmp_path / "grievances.sqlite3"
    repository.initialize(database)
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    monkeypatch.setattr(supabase, "fetch_grievances", lambda: [{
        "record_id": 802, "id": 56, "grievance": "New complaint", "place": "Town", "resolution": ""
    }])
    monkeypatch.setattr(supabase, "fetch_assessments", lambda: [])
    monkeypatch.setattr(supabase_sync, "run_assessment", lambda *_: pytest.fail("dashboard load ran inference"))

    supabase_sync.load_supabase_grievances(database)
    stored = repository.get_by_external_id(database, "supabase:56")

    assert stored["assessment"] is None
    assert stored["records"][0]["remarks"] == ""


def test_assess_one_supabase_grievance_uses_fresh_source_and_reuses_saved_result(tmp_path: Path, monkeypatch):
    database = tmp_path / "grievances.sqlite3"
    repository.initialize(database)
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    source_row = {
        "record_id": 803, "id": 57, "grievance": "Streetlight is broken.",
        "place": "Market Road", "resolution": "The work is done.",
    }
    remote_assessments = []
    model_calls = []
    writes = []
    monkeypatch.setattr(supabase, "fetch_grievance_by_id", lambda grievance_id: source_row)
    monkeypatch.setattr(supabase, "fetch_assessment_by_record_id",
                        lambda record_id: remote_assessments[0] if remote_assessments else None)

    def run_model(classifier, body):
        model_calls.append(body)
        return {"resolution_score": 91, "resolution_category": "Fully Resolved"}

    def save_batch(rows):
        writes.extend(rows)
        remote_assessments[:] = rows

    monkeypatch.setattr(supabase_sync, "run_assessment", run_model)
    monkeypatch.setattr(supabase, "save_assessments", save_batch)

    first = supabase_sync.assess_supabase_grievance(57, lambda: StubClassifier(), database)
    second = supabase_sync.assess_supabase_grievance(57, lambda: StubClassifier(), database)

    assert first["assessment"]["resolution_score"] == 91
    assert first["cached"] is False
    assert model_calls[0].complaint_text == source_row["grievance"]
    assert model_calls[0].records[0].remarks == source_row["resolution"]
    assert writes[0]["grievance_record_id"] == 803
    assert second["cached"] is True
    assert len(model_calls) == 1
