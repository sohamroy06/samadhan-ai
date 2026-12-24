import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import settings
from app.main import app
from stub import StubClassifier

DEMO = Path(__file__).resolve().parent.parent / "data" / "demo_attachments"


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def stubbed(client):
    saved = client.app.state.clf
    client.app.state.clf = StubClassifier()
    yield client
    client.app.state.clf = saved


def test_real_loading_path_with_standin_onnx(client):
    h = client.get("/api/v1/health").json()
    assert h["model_loaded"] and h["model"]["ensemble_size"] == 3 and h["capabilities"]["pdf"]
    assert client.get("/health").json() == {"status": "ok"}
    r = client.post("/api/v1/classify", json={"texts": ["Cleaning done.", "Letter issued."]}).json()
    assert len(r["results"]) == 2


def test_ui_and_static_data(client):
    assert "SAMADHAN" in client.get("/").text
    assert len(client.get("/api/v1/samples").json()["cases"]) >= 5
    assert client.get("/api/v1/model-card").json()["evaluation"]["n"] == 100


def test_auth(client, monkeypatch):
    monkeypatch.setattr(settings, "API_KEY", "s3cret")
    assert client.get("/health").status_code == 200                          # liveness stays open
    r = client.get("/api/v1/health")
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized" and r.headers["x-request-id"]
    assert client.get("/api/v1/health", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/v1/health", headers={"X-API-Key": "s3cret"}).status_code == 200


def test_error_format_and_request_id(client):
    r = client.post("/api/v1/assess", json={"records": []}, headers={"X-Request-ID": "abc-123"})
    j = r.json()
    assert r.status_code == 422 and j["error"]["code"] == "validation_error" and j["error"]["request_id"] == "abc-123"
    assert j["error"]["details"] and r.headers["x-request-id"] == "abc-123"
    assert client.post("/api/v1/classify", json={"texts": ["ok", "  "]}).json()["error"]["code"] == "validation_error"


def test_payload_too_large(client, monkeypatch):
    monkeypatch.setattr(settings, "MAX_BODY_BYTES", 50)
    r = client.post("/api/v1/assess", json={"records": [{"department": "A", "remarks": "x" * 200}]})
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"


def test_model_unavailable_is_503_with_clear_message(client):
    saved = client.app.state.clf
    client.app.state.clf, client.app.state.load_error = None, "FileNotFoundError: demo"
    try:
        r = client.post("/api/v1/assess", json={"records": [{"department": "A", "remarks": "x"}]})
        assert r.status_code == 503 and r.json()["error"]["code"] == "model_unavailable"
        assert client.get("/health").json() == {"status": "degraded"}
        assert client.get("/api/v1/health").json()["model_loaded"] is False
    finally:
        client.app.state.clf = saved


def test_supabase_sync_runs_only_for_first_list_page(client, monkeypatch):
    from app import main

    calls = []
    monkeypatch.setattr(settings, "SUPABASE_SOURCE_REQUESTED", True)
    monkeypatch.setattr(main, "load_supabase_grievances", lambda *_: calls.append("load"))

    assert client.get("/api/v1/grievances?offset=500").status_code == 200
    assert calls == []
    assert client.get("/api/v1/grievances?offset=0").status_code == 200
    assert calls == ["load"]


def test_supabase_assessment_refresh_is_separate_background_action(stubbed, monkeypatch):
    from app import main

    calls = []
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    monkeypatch.setattr(main, "_refresh_supabase_assessments", lambda *args: calls.append(args))

    response = stubbed.post("/api/v1/grievances/refresh-assessments")

    assert response.status_code == 202
    assert response.json()["status"] == "scheduled"
    assert len(calls) == 1


def test_supabase_assessment_refresh_status_reports_failure(stubbed, monkeypatch):
    from app import main, supabase

    def fail_refresh(*_):
        raise supabase.SupabaseError("Supabase assessment write failed safely.")

    monkeypatch.setattr(main, "sync_grievances", fail_refresh)
    main._refresh_supabase_assessments(stubbed.app, StubClassifier(), settings.DATABASE_PATH)

    response = stubbed.get("/api/v1/grievances/refresh-assessments/status")

    assert response.status_code == 200
    assert response.json() == {
        "status": "failed",
        "error": "Supabase assessment write failed safely.",
    }


def test_supabase_assessment_refresh_status_reports_completion(stubbed, monkeypatch):
    from app import main

    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    monkeypatch.setattr(main, "sync_grievances",
                        lambda *_: {"source_count": 101, "assessed": 100, "reused": 1})

    scheduled = stubbed.post("/api/v1/grievances/refresh-assessments")
    status = stubbed.get("/api/v1/grievances/refresh-assessments/status")

    assert scheduled.status_code == 202
    assert status.json() == {
        "status": "completed",
        "source_count": 101,
        "assessed": 100,
        "reused": 1,
    }


def test_grievance_endpoint_maps_aliased_supabase_resolution(stubbed, monkeypatch):
    from app import main, supabase

    source_row = {
        "record_id": 9001,
        "id": "alias-resolution-001",
        "grievance": "Streetlight is not working.",
        "place": "Market Road",
        "resolution": "The light was replaced and checked.",
    }
    assessment = stubbed.post("/api/v1/assess", json={
        "complaint_text": "Streetlight is not working.",
        "records": [{"department": "Department action", "role": "Lead",
                     "remarks": "The light was replaced and checked."}],
    }).json()
    monkeypatch.setattr(settings, "SUPABASE_SOURCE_REQUESTED", True)
    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    monkeypatch.setattr(supabase, "fetch_grievances", lambda: [source_row])
    monkeypatch.setattr(supabase, "fetch_assessments", lambda: [{
        "grievance_id": "different-id",
        "grievance_record_id": 9001,
        "source_hash": "saved",
        "assessment": assessment,
    }])
    monkeypatch.setattr(main, "run_assessment", lambda *_: pytest.fail("dashboard load ran inference"))

    response = stubbed.get("/api/v1/grievances?limit=500&offset=0")

    assert response.status_code == 200
    saved = next(item for item in response.json()["items"] if item["external_id"] == "supabase:alias-resolution-001")
    assert saved["place"] == "Market Road"
    assert saved["records"][0]["remarks"] == source_row["resolution"]
    assert saved["assessment"] == assessment


def test_supabase_row_assess_button_endpoint_returns_score(stubbed, monkeypatch, tmp_path):
    from app import repository, supabase

    monkeypatch.setattr(settings, "SUPABASE_ENABLED", True)
    monkeypatch.setattr(settings, "DATABASE_PATH", tmp_path / "dashboard.sqlite3")
    repository.initialize(settings.DATABASE_PATH)
    monkeypatch.setattr(supabase, "fetch_grievance_by_id", lambda grievance_id: {
        "record_id": 2339,
        "id": grievance_id,
        "grievance": "Ground adjoining the veterinary hospital has accumulated garbage.",
        "place": "Sector 38",
        "resolution": "The work is done; garbage has been removed.",
    })
    monkeypatch.setattr(supabase, "fetch_assessment_by_record_id", lambda _: None)
    saved_batches = []
    monkeypatch.setattr(supabase, "save_assessments", lambda rows: saved_batches.extend(rows))

    response = stubbed.post("/api/v1/grievances/supabase/2026001923/assess")

    assert response.status_code == 200
    result = response.json()
    assert result["assessment"]["resolution_score"] is not None
    assert result["assessment"]["department_results"][0]["remarks"] == "The work is done; garbage has been removed."
    assert saved_batches[0]["grievance_record_id"] == 2339


def test_extract_endpoint(client):
    ok = client.post("/api/v1/extract", files={"file": ("r.pdf", (DEMO / "action_report_text.pdf").read_bytes(), "application/pdf")})
    j = ok.json()
    assert ok.status_code == 200 and j["method"] == "pdf_text" and "desilted" in j["text"].lower() and j["language"]["english_ok"]
    bad = client.post("/api/v1/extract", files={"file": ("a.exe", b"MZ junk", "application/octet-stream")})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "validation_error"


def test_assess_with_attachment_over_http(stubbed):
    body = {"complaint_text": "Sewer overflow", "records": [{
        "department": "PH", "role": "Lead", "remarks": "Report is attached.",
        "attachments": [{"filename": "r.pdf", "content_base64": base64.b64encode((DEMO / "action_report_text.pdf").read_bytes()).decode()}]}]}
    r = stubbed.post("/api/v1/assess", json=body)
    j = r.json()
    assert r.status_code == 200 and j["resolution_category"] == "Fully Resolved"
    d = j["department_results"][0]
    assert d["status_source"] == "attachment" and d["attachment"]["used"] and j["needs_review"]
    assert j["attachment_mode"] == "assist"


def test_every_sample_case_runs(stubbed):
    for case in stubbed.get("/api/v1/samples").json()["cases"]:
        r = stubbed.post("/api/v1/assess", json={"complaint_text": case["complaint_text"], "records": case["records"]})
        assert r.status_code == 200, case["id"]


def test_grievance_is_persisted_and_duplicate_delivery_does_not_rerun_model(stubbed, monkeypatch):
    from app import main

    body = {
        "external_id": "test-live-complaint-001",
        "complaint_text": "The sewer is overflowing near the market.",
        "place": "Market Road",
        "records": [{"department": "Public Health", "role": "Lead", "remarks": "The line was cleared."}],
    }
    created = stubbed.post("/api/v1/grievances", json=body)
    assert created.status_code == 200
    saved = created.json()
    assert saved["cached"] is False
    assert saved["external_id"] == body["external_id"]
    assert saved["complaint_text"] == body["complaint_text"]
    assert saved["place"] == body["place"]
    assert saved["assessment"]["department_results"][0]["department"] == "Public Health"

    page = stubbed.get("/api/v1/grievances?limit=1&offset=0")
    assert page.status_code == 200 and page.json()["total"] >= 1
    detail = stubbed.get("/api/v1/grievances/" + saved["id"])
    assert detail.status_code == 200 and detail.json()["assessment"] == saved["assessment"]

    monkeypatch.setattr(main, "run_assessment", lambda *_: pytest.fail("duplicate delivery reran inference"))
    duplicate = stubbed.post("/api/v1/grievances", json={**body, "complaint_text": "Updated complaint text"})
    assert duplicate.status_code == 200
    assert duplicate.json()["cached"] is True
    assert duplicate.json()["assessment"] == saved["assessment"]
    assert duplicate.json()["complaint_text"] == body["complaint_text"]


def test_concurrent_duplicate_delivery_runs_model_once(stubbed, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock
    from time import sleep

    from app import main

    original = main.run_assessment
    calls = 0
    calls_lock = Lock()

    def counted_assessment(*args):
        nonlocal calls
        with calls_lock:
            calls += 1
        sleep(0.1)
        return original(*args)

    monkeypatch.setattr(main, "run_assessment", counted_assessment)
    body = {
        "external_id": "test-concurrent-delivery",
        "complaint_text": "The water connection is broken.",
        "records": [{"department": "Water", "remarks": "Pipe repaired."}],
    }
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: stubbed.post("/api/v1/grievances", json=body), range(2)))

    assert calls == 1
    assert all(response.status_code == 200 for response in responses)
    assert sorted(response.json()["cached"] for response in responses) == [False, True]


def test_reassess_updates_saved_grievance(stubbed):
    body = {
        "external_id": "test-live-complaint-update",
        "complaint_text": "Water is leaking.",
        "records": [{"department": "Water", "remarks": "Inspection pending."}],
    }
    created = stubbed.post("/api/v1/grievances", json=body).json()
    updated = stubbed.put("/api/v1/grievances/" + created["id"], json={
        "complaint_text": body["complaint_text"],
        "records": [{"department": "Water", "remarks": "Pipe repaired and checked."}],
    })
    assert updated.status_code == 200
    assert updated.json()["id"] == created["id"]
    assert updated.json()["created_at"] == created["created_at"]
    assert updated.json()["updated_at"] >= created["updated_at"]
    assert updated.json()["records"][0]["remarks"] == "Pipe repaired and checked."


def test_openapi_document_is_typed(client):
    spec = client.get("/openapi.json").json()
    assert {"/api/v1/assess", "/api/v1/grievances", "/api/v1/grievances/{grievance_id}",
            "/api/v1/grievances/supabase/{supabase_id}/assess", "/api/v1/classify",
            "/api/v1/extract", "/api/v1/health"} <= set(spec["paths"])
    assert "AssessOut" in spec["components"]["schemas"] and "AttachmentIn" in spec["components"]["schemas"]
    assert "StoredGrievanceOut" in spec["components"]["schemas"]
