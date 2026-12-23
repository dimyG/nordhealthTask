# Idempotent Bulk Import Service (Part 1)

Standalone HTTP prototype built with Python, Django, Django REST Framework (DRF), and SQLite (WAL mode) so veterinary clinic migration batches can be retried sequentially or concurrently without ever creating duplicate clients or patients.

---

## Setup & Installation

Create a virtual environment, install dependencies, and initialize the SQLite database:

```bash
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows (PowerShell):
.venv\Scripts\Activate.ps1

pip install -e .
python manage.py migrate
```

## One Command to Start the Service

```bash
python manage.py runserver
```

## One Command to Run the Tests

```bash
python manage.py test
```

*(For verbose output: `python manage.py test -v 2`.)*

---

## Architecture & Data Schema

- **Stack:** Python 3.12+ (tested on 3.14), Django, Django REST Framework (`DefaultRouter`, `ClinicViewSet`, built-in serializer validation and error handling), and SQLite.
- **No Message Broker for Part 1:** Part 1 requires a synchronous HTTP response returning each record's outcome and assigned Provet ID, plus single-command startup and testing. A broker like RabbitMQ still delivers at-least-once, so database-level uniqueness and conflict rules are required regardless. A message broker belongs to post-commit asynchronous side effects (such as Part 2's welcome-email notifications via a transactional outbox), not synchronous bulk ingestion.
- **Database Schema (`imports/models.py`):**
  - All tables inherit `created_at` and `updated_at` from `TimestampedModel`.
  - **`Clinic`**: `id`, `name`, `created_at`, `updated_at`.
  - **`Client` (Pet Owner)**: `id`, `clinic` (FK, `PROTECT`), `source_id`, `first_name`, `last_name`, `email` (optional, normalized lowercase/`None`), `source_updated_at` (mandatory UTC `DateTimeField`), `created_at`, `updated_at`. Enforces `UNIQUE(clinic_id, source_id)`.
  - **`Patient` (Animal)**: `id`, `clinic` (FK, `PROTECT`), `owner` (FK -> `Client`, `PROTECT`), `source_id`, `name`, `species`, `date_of_birth` (optional `YYYY-MM-DD`), `source_updated_at` (mandatory UTC `DateTimeField`), `created_at`, `updated_at`. Enforces `UNIQUE(clinic_id, source_id)`.
  - **Why `Patient` stores `clinic` directly:** SQL databases cannot enforce a `UNIQUE` constraint across a `JOIN` (`owner.clinic_id, patient.source_id`). Storing `clinic` on `Patient` lets the database enforce `UNIQUE(clinic_id, source_id)` directly while the service resolves owners strictly inside the same `clinic_id`.
- **SQLite Concurrency Model (`config/settings.py`, `imports/apps.py`, `imports/services.py`):**
  - Configured with `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA busy_timeout=20000`, `PRAGMA foreign_keys=ON`, and `transaction_mode="IMMEDIATE"` (`BEGIN IMMEDIATE`).
  - Each record runs in its own short `transaction.atomic()` block so concurrent workers queue cleanly without `database is locked` errors, failures are isolated per record, and mid-batch retries resume cleanly.
  - `IntegrityError` recovery retries once in a fresh transaction as defense-in-depth for non-serialized engines like PostgreSQL.

---

## API Endpoints

All endpoints accept and return JSON under `/api/`:

- `POST /api/clinics` - Create a clinic (`{"name": "Kettu Vet Helsinki"}`) -> `201 Created`
- `GET /api/clinics` - List clinics -> `200 OK`
- `POST /api/clinics/<clinic_id>/clients/bulk` - Bulk import clients -> `200 OK`
- `POST /api/clinics/<clinic_id>/patients/bulk` - Bulk import patients -> `200 OK`

### Request Format

Both bulk endpoints accept `{"records": [...]}` where every record includes a mandatory `source_updated_at` as a UTC Unix timestamp (integer or float seconds):

```json
{
  "records": [
    {
      "source_id": "legacy-c-1",
      "first_name": "Anna",
      "last_name": "Korhonen",
      "email": "anna@example.com",
      "source_updated_at": 1736500000
    }
  ]
}
```

Patient record shape:

```json
{
  "records": [
    {
      "source_id": "legacy-p-1",
      "name": "Musti",
      "species": "dog",
      "date_of_birth": "2021-05-14",
      "owner_source_id": "legacy-c-1",
      "source_updated_at": 1736500000
    }
  ]
}
```

### Response Format (`200 OK`)

```json
{
  "summary": {
    "total": 4,
    "created": 1,
    "updated": 1,
    "already_existed": 1,
    "failed": 1
  },
  "results": [
    {"index": 0, "source_id": "legacy-c-1", "status": "created", "id": 10},
    {"index": 1, "source_id": "legacy-c-2", "status": "updated", "id": 11},
    {"index": 2, "source_id": "legacy-c-3", "status": "already_existed", "id": 12},
    {
      "index": 3,
      "source_id": "legacy-c-4",
      "status": "failed",
      "id": 13,
      "error": {
        "code": "stale_update",
        "message": "Incoming source_updated_at is older than the stored record."
      }
    }
  ]
}
```

---

## How Requirements 1-5 Are Met

1. **Batches with a result per record:** Each record is validated individually via DRF serializers (`ClientRecordSerializer` / `PatientRecordSerializer`) and committed in its own `transaction.atomic()` block. `results` preserves exact input order with `status`, assigned `id`, and structured `error` (`validation_error`, `owner_not_found`, `stale_update`, `conflict`).
2. **Patients need an existing owner:** Patient import queries `Client` scoped to `(clinic, owner_source_id)` before creating or updating. Missing or cross-clinic owners fail only that patient (`owner_not_found`, `id: null`), while valid siblings succeed.
3. **Retrying is always safe:** `UNIQUE(clinic_id, source_id)` prevents duplicates at the DB layer, SQLite WAL + `BEGIN IMMEDIATE` + `busy_timeout=20000` eliminates concurrent lock failures, and existing records always return their original Provet `id`.
4. **Changed data on resend (Timestamp-guarded upsert):** Mandatory UTC Unix `source_updated_at` resolves resends cleanly:
   - Identical business fields (`T_in <= T_stored`): no write, returns `already_existed` with same `id`.
   - Identical business fields (`T_in > T_stored`): advances `source_updated_at` (preserving `A -> B -> A` revert monotonicity) and returns `already_existed` with same `id`.
   - Different business fields (`T_in > T_stored`): updates record and `source_updated_at`, returns `updated` with same `id`.
   - Different business fields (`T_in < T_stored`): keeps stored data untouched, returns `failed` (`stale_update`) with same `id`.
   - Different business fields (`T_in == T_stored`): keeps stored data untouched, returns `failed` (`conflict`) with same `id`.
5. **Tests that prove it:** 30 automated tests across `imports/tests/` (`test_batches_and_validation.py`, `test_patients_and_clinics.py`, `test_idempotency_and_updates.py`, `test_concurrency.py`) run against a file-backed SQLite WAL database, covering validation, multi-clinic isolation, missing/cross-clinic owners, sequential/within-batch idempotency, timestamp conflict rules, `IntegrityError` recovery, 8-thread concurrent duplicate batches, and 5-thread concurrent mixed-timestamp races.

---

## Out-of-Scope Items (How We Would Approach Them)

- **Owners arriving after their patients, or in the same request:** Allow an explicit two-phase staging/pending-link queue or split same-request payloads so owners commit before dependent patients, with a dead-letter report for unresolved `owner_source_id` references after batch completion.
- **Slowing down (throttling) the migration tool when overloaded:** Enforce DRF rate limiting or adaptive concurrency limits returning `429 Too Many Requests` with a `Retry-After` header when DB queue depth or latency crosses a threshold.
- **Reporting progress across a run that takes days:** Persist a `MigrationRun` and `MigrationBatch` checkpoint table keyed by `batch_id` so the migration tool tracks processed offsets, per-status counts, and resumable cursors.

---

## What We Would Do Next / Left Out

- **Production PostgreSQL deployment:** Switch `DATABASES` to PostgreSQL with connection pooling and add `.select_for_update()` on existing-row lookups inside `_run_client_transaction` and `_run_patient_transaction` for row-level locking under MVCC.
- **Post-commit notifications (Part 2):** Persist a transactional outbox event inside the same transaction as `Client` creation and publish asynchronously via a background worker / RabbitMQ with retry and dead-letter handling.
- **Auth, observability & batch performance:** Add API token authentication, structured logging/metrics per clinic/batch, and optional bulk prefetching if single-batch sizes grow into thousands of records.
- **Part 2 written reply:** Left out here as requested (focusing on Part 1 code and tests).

---

## How AI Tools Were Used

- Used an AI coding assistant to brainstorm the architecture, explore trade-offs (DRF vs. plain Django, SQLite vs. PostgreSQL, broker vs. synchronous DB constraints), write the design spec and implementation plan, and generate boilerplate, implementation, and tests under TDD.
- Human review and corrections guided key design choices: switching from conflict-rejection (Option A) to timestamp-guarded upserts (Option C) with mandatory UTC Unix `source_updated_at`, adding an explicit `Clinic` table and `(clinic_id, source_id)` uniqueness, removing redundant outer batch transactions in favor of per-record transactions, adding `updated_at` across all tables via `TimestampedModel`, adopting DRF built-ins, and verifying the `A -> B -> A` revert monotonicity and concurrent mixed-timestamp race cases.
