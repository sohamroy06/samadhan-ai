# SAMADHAN Supabase dashboard changes

**Date:** December 21, 2026

## Summary

Fixed the dashboard's slow Supabase initial load and added a way to score individual Supabase grievances on demand. Initial dashboard loading now retrieves grievance data and saved assessment JSON without running the model. Inference is kept separate from loading: users can assess one row from the dashboard or schedule a background refresh for all missing or outdated assessments.

## Investigation

The first request to `GET /api/v1/grievances` previously called the full Supabase sync. That sync fetched grievances and saved assessments, then ran the model for every missing or outdated assessment and made individual writes for each result before returning the dashboard page. For thousands of records, this synchronous work was the main source of the 120-second timeout.

The existing lookup also used the wrong association: it matched source `id` against assessment `grievance_id`. The configured schema instead links `grievances.record_id` to `grievance_assessments.grievance_record_id`.

During follow-up investigation of grievance `2026001923`, the source row was present (`record_id` 2339), but there was no matching saved assessment. The dashboard correctly had no score to show; the initial load was intentionally not running inference. A per-row assessment action was added so the user can request that score directly.

## Changes made

### Supabase reads and matching

- Paginated grievance reads now select `record_id`, `id`, `grievance`, `place`, and `resolution_remarks`. `resolution_remarks` is aliased to the existing internal name `resolution`.
- Assessment reads now include `grievance_record_id`, and saved results are matched using that foreign key against the grievance's `record_id`.
- The default Supabase page size was raised from 500 to 1,000 (within the existing maximum), reducing the number of page requests for the 3,705 source rows.
- Dashboard hydration fetches the source rows and assessment rows concurrently, then upserts the page of results into local SQLite in one batched operation rather than doing individual local lookups/writes per grievance.
- Existing assessment JSON is loaded as saved. A missing or stale hash does not trigger model inference during dashboard loading.

### Assessment workflows

- Added `POST /api/v1/grievances/supabase/{supabase_id}/assess` for the dashboard's per-row **Assess** button. It fetches the selected grievance's current complaint and resolution remarks, runs the existing model pipeline when no current saved assessment exists, writes the result to the existing assessment table linked by `grievance_record_id`, and returns the saved dashboard record.
- A current assessment with a matching source hash is reused instead of rerunning inference.
- Kept `POST /api/v1/grievances/refresh-assessments` as a separate bulk action. It identifies missing or changed assessments, processes them outside the initial GET, and writes results in batches.
- No Supabase tables were created, altered, or deleted, and no existing rows were deleted.

### Dashboard and API contract

- Unscored Supabase rows now say **Not scored yet** and show a per-row **Assess** button. While requested, the button shows a loading state; on success the score and assessment details render in the row, and on error the user sees a retry action and error message.
- Updated dashboard copy to explain that loading does not run inference and that the user can assess an individual grievance or use the bulk refresh.
- Regenerated `docs/openapi.json` to include the per-row assessment endpoint.
- Updated the Supabase integration documentation and README to describe the actual keys and the two separate assessment workflows.

## Files changed

- `app/supabase.py` — paginated source/assessment reads, single-row reads, and batched assessment writes.
- `app/supabase_sync.py` — no-inference dashboard hydration, FK matching, bulk refresh, and selected-row assessment.
- `app/repository.py` — batched SQLite hydration of Supabase grievances and assessments.
- `app/main.py` — dashboard loading behavior and selected-row assessment route.
- `app/settings.py` — Supabase page-size default.
- `app/schemas.py` — permits rows without a saved assessment to be represented in the API response.
- `app/static/index.html` — per-row Assess action, loading/error feedback, and refreshed dashboard messaging.
- `tests/test_supabase_sync.py`, `tests/test_api.py` — coverage for FK matching, no-inference loading, assessment reuse, and the per-row endpoint.
- `docs/INTEGRATION.md`, `README.md`, `docs/openapi.json` — updated usage and API documentation.

## Verification

- Full test suite: **79 passed, 6 skipped**.
- Tested that initial dashboard hydration does not run inference.
- Tested that one-row assessment uses current source text and action remarks, writes using `grievance_record_id`, returns the score, and reuses a current saved result.
- The new endpoint is present in the generated OpenAPI document.

No assessment was run against the live grievance during this work; the per-row action is available to run it when requested from the dashboard.

## Follow-up — December 22, 2026

The bulk assessment refresh now checkpoints each 100 completed model evaluations to Supabase and local SQLite, then
saves a final partial batch when processing finishes. This preserves completed assessment results if a later part of
the refresh fails. The refresh still processes only missing or outdated assessments.

The source contains multiple records with the same public grievance ID, so new assessment-table primary keys now
include both the public ID and `record_id`. Existing assessment keys are preserved when updating those records. The
dashboard now polls refresh status, reloads results after completion, and shows background failures instead of only
reporting that the job was scheduled.

## Follow-up loading investigation

- Confirmed the source table's action column is `resolution_remarks`; the Supabase query aliases it as `resolution` so existing assessment code keeps using its established field name. Added mocked coverage for the REST SELECT alias and `/api/v1/grievances` mapping.
- Added a 120-second timeout to dashboard API requests and made initialization failures visible in the dashboard, including when health or sample loading fails. This prevents a failed startup request from leaving the page showing only a loading state.
- During the browser investigation, the shared page used `127.0.0.1:8011`, while this project's `run.py` binds to `127.0.0.1:8000`. Neither port was accepting connections at the time, so the live Supabase endpoint could not be verified; the service needs to be running at the correct port before dashboard data can load.
- Verification after the Supabase alias fix: **20 focused tests passed** and **74 tests passed, 6 skipped** in the full Python suite. The live Supabase service was not queried.

## Grievance tracker demo page

- Made **Grievance tracker** the opening tab and styled its table to follow the provided Lok Samadhan grievance-tracking example: grievance number, location, complaint description, action remarks, AI overview, and current status.
- The table loads saved grievance records from the dashboard API, including imported Supabase grievances when Supabase is configured. Without a Supabase source, the six bundled sample cases are added as demo records when missing. Demo records are examples, not live portal data.
- Each scored row shows the estimated resolution percentage, overall resolution category, and per-department status labels. The expandable AI explanation shows evidence, warnings, confidence, and whether officer review is recommended. Unscored Supabase rows offer a per-row **Assess** action; the bulk action can schedule assessment of missing or outdated records.
- Added filtering by grievance number, dashboard reload, and an **Assess new grievance** shortcut. The table displays the existing grievance place and action remarks, and indicates when data is not scored rather than inventing a result.
- Updated the README demo walkthrough to cover the dashboard and explain that scores are indicative and should be verified before closing.

### Files touched for the tracker presentation

- `app/static/index.html` — dashboard table, AI overview and status rendering, search, reload, per-row and bulk assessment actions, and new-grievance navigation.
- `README.md` — dashboard demo walkthrough and guidance for saved demo records and assessments.
