# Idempotent Bulk Import Service (Part 1) - Design Specification

**Date:** 2026-12-23
**Source Brief:** `tse-case-study-idempotent-bulk-import.pdf` (Part 1)
**Stack:** Python 3.14, Django, Django REST Framework (DRF), SQLite (WAL mode)

---

## 1. Goal & Scope

Build a small, standalone HTTP service that accepts bulk imports of veterinary **clients** (pet owners) and **patients** (animals) per clinic, ensuring that repeated or concurrent migration batches can **never** create duplicate records while always returning consistent Provet IDs and clear per-record outcomes.

### In Scope (Part 1)
- Multi-clinic scoping with an explicit `Clinic` table and database-level uniqueness on `(clinic_id, source_id)`.
- Bulk create/upsert HTTP endpoints for clients and patients with per-record status reporting.
- Patient-to-owner resolution via `(clinic_id, owner_source_id)` where missing owners fail only that patient.
- Safe sequential and concurrent retries without duplicates or SQLite lock errors.
- Timestamp-guarded updates (`source_updated_at` as a mandatory UTC Unix timestamp) for changed data on resend.
- Automated test suite proving Requirements 1-4, including multi-threaded concurrent duplicate and mixed-timestamp races.
- README with one command to install, one command to start the service, one command to run tests, design rationale, and brief notes on out-of-scope items.

### Explicitly Out of Scope (Not Built; Noted Briefly in README)
- Owners arriving after their patients, or in the same request.
- Throttling / backpressure when the service is overloaded.
- Progress reporting across multi-day migration runs.
- Authentication/authorization or frontend UI.
- Part 2 (half-page written reply to the migration team) unless requested separately.

---

## 2. Architecture & Design Decisions

### Why No Message Broker (No RabbitMQ)
Part 1 requires a synchronous HTTP response reporting each record's outcome and assigned ID, plus trivial 1-command startup and test execution. Introducing RabbitMQ would either force an asynchronous polling API or add RPC-over-MQ failure modes without removing the need for database-level deduplication (since brokers deliver at-least-once). A message broker belongs to post-commit asynchronous side effects (such as Part 2's welcome emails via a transactional outbox), not synchronous bulk ingestion.

### Why Django REST Framework (DRF) - Lean on Built-Ins
We use DRF built-in functionality wherever possible instead of custom HTTP/validation boilerplate:
- **`DefaultRouter(trailing_slash=False)` + `ClinicViewSet` (`ListModelMixin`, `CreateModelMixin`, `GenericViewSet`)**: Provides `GET /api/clinics`, `POST /api/clinics`, built-in `self.get_object()` `404` handling, `405` handling, JSON parsing, Browsable API, and `@action` routes for client/patient bulk imports.
- **DRF built-in exception handler & parsers**: Standard DRF `400 Bad Request`, `404 Not Found`, and `405 Method Not Allowed` responses with zero custom exception-handling code.
- **DRF built-in serializers & fields**: `ClinicSerializer` (`ModelSerializer`), `BulkImportRequestSerializer` (`ListField`), `ClientRecordSerializer`, and `PatientRecordSerializer` (plain `Serializer` subclasses using built-in `CharField`, `EmailField`, `DateField`), plus `BatchResultSerializer` for output serialization.
  - Plain `Serializer` (not `ModelSerializer`) is used for bulk records so DRF's automatic `UniqueValidator` does not reject idempotent retries as validation errors.
  - Bulk records are validated **one by one** inside the import loop (not `many=True`) so a malformed record fails individually while the rest of the batch succeeds.
  - Only **one** tiny custom DRF field is introduced - `UnixTimestampField` - because DRF does not ship a built-in Unix-epoch timestamp field.

### Module Structure

```
nordhealthTask/
├── manage.py
├── pyproject.toml
├── README.md
├── config/
│   ├── __init__.py
│   ├── settings.py        # DRF config + SQLite WAL + BEGIN IMMEDIATE + file-backed test DB
│   ├── urls.py            # Mounts DRF router under /api/
│   └── wsgi.py
└── imports/
    ├── __init__.py
    ├── apps.py            # Registers SQLite PRAGMA hook on connection_created
    ├── models.py          # TimestampedModel, Clinic, Client, Patient
    ├── serializers.py     # DRF serializers & UnixTimestampField
    ├── services.py        # Deep module: per-record transactions, upsert & conflict engine
    ├── views.py           # ClinicViewSet with bulk import @actions
    ├── urls.py            # DRF DefaultRouter registration
    ├── migrations/
    │   └── 0001_initial.py
    └── tests/
        ├── __init__.py
        ├── test_batches_and_validation.py
        ├── test_patients_and_clinics.py
        ├── test_idempotency_and_updates.py
        └── test_concurrency.py
```

### Module Responsibilities
- **`imports/models.py`**: Owns schema, foreign keys, timestamps, and database `UNIQUE` constraints.
- **`imports/serializers.py`**: Owns all DRF request/response validation and serialization (`ClinicSerializer`, `BulkImportRequestSerializer`, `UnixTimestampField`, `ClientRecordSerializer`, `PatientRecordSerializer`, `BatchResultSerializer`).
- **`imports/services.py`**: Deep module exposing two small public functions - `import_clients(clinic, raw_records)` and `import_patients(clinic, raw_records)` - returning a `BatchResult` dataclass. Validates each record via its DRF serializer, runs per-record atomic transactions, resolves owners, applies timestamp conflict rules, and handles `IntegrityError` recovery.
- **`imports/views.py`**: Thin DRF `ClinicViewSet` (`ListModelMixin`, `CreateModelMixin`, `GenericViewSet`) with `@action` endpoints for `clients/bulk` and `patients/bulk`. Delegates envelope validation to `BulkImportRequestSerializer`, clinic lookup to `self.get_object()`, business logic to `services.py`, and output formatting to `BatchResultSerializer`.
- **`imports/apps.py`**: Hooks Django's `connection_created` signal for SQLite connections to apply durability, concurrency, and foreign-key pragmas on every connection.

---

## 3. Data Schema & Constraints

All models inherit from an abstract `TimestampedModel` base class providing `created_at` (`auto_now_add=True`) and `updated_at` (`auto_now=True`). All primary keys use Django's `BigAutoField`.

### `Clinic`
| Column | Type | Constraints / Notes |
|---|---|---|
| `id` | `BigAutoField` | Primary key |
| `name` | `CharField(max_length=255)` | Required non-empty display name |
| `created_at` | `DateTimeField` | Auto-set on create (UTC) |
| `updated_at` | `DateTimeField` | Auto-set on save (UTC) |

### `Client` (Pet Owner)
| Column | Type | Constraints / Notes |
|---|---|---|
| `id` | `BigAutoField` | Primary key (returned as Provet ID) |
| `clinic` | `ForeignKey(Clinic, on_delete=PROTECT)` | Owning clinic (`related_name="clients"`) |
| `source_id` | `CharField(max_length=255)` | Legacy system ID |
| `first_name` | `CharField(max_length=255)` | Required |
| `last_name` | `CharField(max_length=255)` | Required |
| `email` | `EmailField(max_length=254, null=True, blank=True)` | Optional; normalized to lowercase or `None`; not unique |
| `source_updated_at` | `DateTimeField` | Mandatory UTC timestamp derived from incoming Unix timestamp |
| `created_at` | `DateTimeField` | Auto-set on create (UTC) |
| `updated_at` | `DateTimeField` | Auto-set on save (UTC) |

- **Constraint:** `UniqueConstraint(fields=["clinic", "source_id"], name="uniq_client_clinic_source_id")`

### `Patient` (Animal)
| Column | Type | Constraints / Notes |
|---|---|---|
| `id` | `BigAutoField` | Primary key (returned as Provet ID) |
| `clinic` | `ForeignKey(Clinic, on_delete=PROTECT)` | Owning clinic (`related_name="patients"`) |
| `owner` | `ForeignKey(Client, on_delete=PROTECT)` | Existing client in the same clinic (`related_name="patients"`) |
| `source_id` | `CharField(max_length=255)` | Legacy system ID |
| `name` | `CharField(max_length=255)` | Required |
| `species` | `CharField(max_length=100)` | Required |
| `date_of_birth` | `DateField(null=True, blank=True)` | Optional (`YYYY-MM-DD`) |
| `source_updated_at` | `DateTimeField` | Mandatory UTC timestamp derived from incoming Unix timestamp |
| `created_at` | `DateTimeField` | Auto-set on create (UTC) |
| `updated_at` | `DateTimeField` | Auto-set on save (UTC) |

- **Constraint:** `UniqueConstraint(fields=["clinic", "source_id"], name="uniq_patient_clinic_source_id")`

### Why `Patient` Stores `clinic` Directly
SQLite and PostgreSQL cannot enforce a `UNIQUE` constraint across a `JOIN` (`owner.clinic_id, patient.source_id`). Removing `clinic` from `Patient` would force either `UNIQUE(source_id)` (breaking multi-clinic isolation when two clinics share legacy IDs) or `UNIQUE(owner_id, source_id)` (allowing duplicate animals in the same clinic if a patient changes owner or arrives referencing a different client). Keeping `clinic` on `Patient` lets the database itself enforce `UNIQUE(clinic_id, source_id)`, while the service guarantees `patient.owner.clinic_id == patient.clinic_id` on every write.

---

## 4. Concurrency, Transactions & Settings

### Django & DRF Settings (`config/settings.py`)
- `INSTALLED_APPS` includes `"rest_framework"` and `"imports"`.
- `REST_FRAMEWORK = {"DEFAULT_AUTHENTICATION_CLASSES": []}` so DRF's default `SessionAuthentication` does not require CSRF tokens on stateless API `POST` calls, while keeping DRF's default parsers, renderers (JSON + Browsable API), and exception handling untouched.
- `DATABASES["default"]["OPTIONS"] = {"timeout": 20, "transaction_mode": "IMMEDIATE"}`
- `DATABASES["default"]["TEST"] = {"NAME": BASE_DIR / "test_db.sqlite3"}` so automated tests exercise real file-backed WAL locking across threads instead of `:memory:`.

### SQLite Pragmas (`imports/apps.py`)
On Django's `connection_created` signal when `connection.vendor == "sqlite"`:
- `PRAGMA journal_mode=WAL;` - enables concurrent readers during writes.
- `PRAGMA synchronous=NORMAL;` - safe WAL durability without per-commit `fsync` stalls.
- `PRAGMA busy_timeout=20000;` - waits up to 20 seconds for write locks instead of failing immediately.
- `PRAGMA foreign_keys=ON;` - enforces SQLite foreign key constraints at the DB engine level.

### Per-Record Atomic Transactions
Each valid record in a batch is processed in its own short `with transaction.atomic():` block (no outer batch transaction, no savepoints):
1. `BEGIN IMMEDIATE` acquires SQLite's write lock at transaction start, preventing read-to-write lock-upgrade deadlocks (`database is locked`) that bypass `busy_timeout` under default `BEGIN DEFERRED`.
2. Inside the transaction, the service looks up the existing record by `(clinic, source_id)` (and owner by `(clinic, owner_source_id)` for patients) and executes create, update, no-op, or conflict rejection.
3. Because each record commits independently:
   - Any failure (`validation_error`, `owner_not_found`, `stale_update`, `conflict`) affects only that record.
   - Lock hold time per transaction is minimal, allowing concurrent workers to interleave cleanly.
   - Mid-batch crashes preserve already-committed records; retrying the batch returns `already_existed` for completed records and creates the remaining ones.
   - Within-batch duplicates behave identically to sequential retries because record N sees record N-1's committed row.
4. **Defense-in-depth for non-serialized databases (e.g., PostgreSQL):** If `create()` ever raises `IntegrityError` due to a concurrent insert race, the service catches `IntegrityError` outside the rolled-back `atomic()` block and retries once inside a fresh `transaction.atomic()` to fetch the winning row and evaluate the exact same timestamp/equality rules.

---

## 5. API Endpoints, Payloads & Validation

All endpoints are registered through DRF's `DefaultRouter(trailing_slash=False)` under `/api/`.

### Endpoints
| Method | Path | Purpose | Status Codes |
|---|---|---|---|
| `POST` | `/api/clinics` | Create a clinic (`{"name": "..."}`) | `201`, `400` |
| `GET` | `/api/clinics` | List all clinics ordered by `id` | `200` |
| `POST` | `/api/clinics/<clinic_id>/clients/bulk` | Bulk import clients for a clinic | `200`, `400`, `404` |
| `POST` | `/api/clinics/<clinic_id>/patients/bulk` | Bulk import patients for a clinic | `200`, `400`, `404` |

Unsupported HTTP methods automatically return DRF's standard `405 Method Not Allowed`.

### Clinic Endpoints (DRF Built-In `ListModelMixin` + `CreateModelMixin`)
- `POST /api/clinics` request: `{"name": "Kettu Vet Helsinki"}`
- `POST /api/clinics` response (`201 Created`):
  ```json
  {
    "id": 1,
    "name": "Kettu Vet Helsinki",
    "created_at": "2026-12-23T10:00:00Z",
    "updated_at": "2026-12-23T10:00:00Z"
  }
  ```
- `GET /api/clinics` response (`200 OK`): JSON array of clinic objects `[...]`.

### Bulk Request Envelopes
Validated by `BulkImportRequestSerializer` (`records = serializers.ListField(child=serializers.JSONField(allow_null=True), allow_empty=True)`):

**Clients (`POST /api/clinics/<clinic_id>/clients/bulk`):**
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

**Patients (`POST /api/clinics/<clinic_id>/patients/bulk`):**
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

### Envelope-Level Error Handling (DRF Built-In)
- Invalid JSON -> DRF `JSONParser` raises `ParseError` -> standard `400 Bad Request`.
- Non-object JSON root, missing `"records"`, or `"records"` not a list -> `BulkImportRequestSerializer.is_valid(raise_exception=True)` -> standard DRF `400 Bad Request`.
- Nonexistent `clinic_id` -> `ClinicViewSet.get_object()` -> standard DRF `404 Not Found`.
- Empty `"records": []` -> `200 OK` with `{"summary": {"total": 0, "created": 0, "updated": 0, "already_existed": 0, "failed": 0}, "results": []}`.

### Per-Record Validation & Normalization (DRF Serializers)
Each item in `"records"` is validated independently via `ClientRecordSerializer` or `PatientRecordSerializer` before opening a DB transaction:
- Non-object items (e.g., `null`, strings, numbers, arrays) fail DRF serializer validation with `validation_error` (`source_id: null`).
- **Required string fields** (`source_id`, `first_name`, `last_name` for clients; `source_id`, `name`, `species`, `owner_source_id` for patients): DRF built-in `CharField(max_length=..., trim_whitespace=True, allow_blank=False)`.
- **Optional `email`** (clients): DRF built-in `EmailField(max_length=254, required=False, allow_null=True, allow_blank=True, default=None)` with `validate_email` normalizing blank `""` -> `None` and lowercasing non-empty values.
- **Optional `date_of_birth`** (patients): DRF built-in `DateField(input_formats=["%Y-%m-%d"], required=False, allow_null=True, default=None)` (accepts `YYYY-MM-DD`, `null`, or omitted).
- **Mandatory `source_updated_at`** (both): custom `UnixTimestampField(serializers.Field)` accepting a finite non-negative `int` or `float` (rejecting `bool`, `str`, `None`, `NaN`, and `inf`), converted via `datetime.fromtimestamp(value, timezone.utc)` into a timezone-aware UTC `datetime`.

### Bulk Response Envelope (`200 OK`, Serialized via `BatchResultSerializer`)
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
    {
      "index": 0,
      "source_id": "legacy-c-1",
      "status": "created",
      "id": 10
    },
    {
      "index": 1,
      "source_id": "legacy-c-2",
      "status": "updated",
      "id": 11
    },
    {
      "index": 2,
      "source_id": "legacy-c-3",
      "status": "already_existed",
      "id": 12
    },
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
- `results` always preserves exact input order with 0-based `index`.
- `id` is populated on `created`, `updated`, `already_existed`, `stale_update`, and `conflict`, and is `null` on `validation_error` and `owner_not_found`.
- `error` is included only when `status == "failed"`, using one of four error codes: `validation_error`, `owner_not_found`, `stale_update`, `conflict`.

---

## 6. Changed-Data & Conflict Resolution Rules (Requirement 4)

For a valid record whose `(clinic_id, source_id)` already exists in the database:

- **Patient owner resolution runs first:** Inside the transaction, look up `Client(clinic=clinic, source_id=owner_source_id)`. If no matching owner exists in this clinic, fail immediately with `owner_not_found` (`id: null`) without modifying any existing patient row.
- **Business fields compared:**
  - Client: `(first_name, last_name, email)`
  - Patient: `(owner_id, name, species, date_of_birth)`

| Business Fields vs Stored | Incoming `T_in` vs Stored `T_stored` | DB Action | Result Status |
|---|---|---|---|
| Identical | `T_in <= T_stored` | No write | `already_existed` (same `id`) |
| Identical | `T_in > T_stored` | Advance `source_updated_at = T_in` | `already_existed` (same `id`) |
| Different | `T_in > T_stored` | Update business fields & `source_updated_at = T_in` | `updated` (same `id`) |
| Different | `T_in < T_stored` | No write (keep newer stored data) | `failed` (`stale_update`, same `id`) |
| Different | `T_in == T_stored` | No write (ambiguous conflict) | `failed` (`conflict`, same `id`) |

**Why advancing `source_updated_at` on identical fields with `T_in > T_stored` matters:** If a record transitions `A (t=100) -> B (t=150) -> A (t=200)` and `t=200` arrives before a delayed `t=150`, advancing the stored timestamp to `200` ensures the delayed `t=150` is properly rejected as `stale_update` rather than rolling the record backward to `B`.

---

## 7. Requirements Traceability (Requirements 1-5)

1. **Req 1 - Batches with a result per record:** Independent DRF per-record serialization and per-record atomic transactions produce an ordered `results` array + `summary`, detailing `created`, `updated`, `already_existed`, or `failed` with structured `error.code` and `error.message`.
2. **Req 2 - Patients need an existing owner:** Owner lookup is scoped to `(clinic, owner_source_id)`. Missing or cross-clinic owners fail only that patient (`owner_not_found`), while all valid records in the batch proceed. `Patient.owner` has a DB-level `FOREIGN KEY` (`PROTECT`).
3. **Req 3 - Retrying is always safe:** `UNIQUE(clinic_id, source_id)` prevents duplicates at the DB layer; SQLite `WAL` + `busy_timeout=20000` + `BEGIN IMMEDIATE` serializes concurrent writes without lock errors; `IntegrityError` fallback provides defense-in-depth; every outcome for an existing record returns its original Provet `id`.
4. **Req 4 - Changed data on resend:** Mandatory UTC Unix `source_updated_at` enables Last-Write-Wins convergence for legitimate deltas (`updated`) while rejecting out-of-order stale retries (`stale_update`) and contradictory same-timestamp payloads (`conflict`).
5. **Req 5 - Tests that prove it:** Verified across four focused test modules using DRF's `APIClient` against a file-backed SQLite database:
   - `test_batches_and_validation.py`: Clinic endpoints, mixed valid/invalid client batches, DRF field/email/date/timestamp validation (including booleans, negative/NaN/string timestamps, non-object items), empty batches, malformed envelopes (`400`), missing clinic (`404`), unsupported methods (`405`).
   - `test_patients_and_clinics.py`: Owner dependency, partial batch success when some owners are missing, cross-clinic owner isolation, multi-clinic identical `source_id` isolation for both clients and patients, patient owner transfer on newer timestamp (valid and nonexistent target owners).
   - `test_idempotency_and_updates.py`: Repeated client & patient batches returning `already_existed` with identical IDs, within-batch duplicates, newer timestamp updates preserving IDs, stale timestamp rejection leaving DB untouched, equal-timestamp conflict rejection leaving DB untouched, `null`/omitted optional field normalization, A -> B -> A revert monotonicity.
   - `test_concurrency.py` (`TransactionTestCase` on file-backed WAL SQLite with DRF `APIClient`):
     - 8 threads synchronized via `threading.Barrier` simultaneously POSTing identical client batches -> 1 `created`, 7 `already_existed` per record, zero lock/500 errors, identical IDs across all threads, exact DB count.
     - Same 8-thread concurrent test for patient batches.
     - Multi-thread concurrent mixed-timestamp race (threads simultaneously submitting timestamps `100, 200, 300, 400, 500` for the same record) -> zero duplicates, zero lock errors, identical IDs, and final DB state always holds `t=500`.

---

## 8. Code Style & Engineering Standards

Implementation will follow all repository conventions in `AGENTS.md`:
- Every class and function includes a docstring that is clear and simple for a new junior user to understand, with `:param`, `:return`, and `:raises` explanations.
- Comments start with a capital letter, end with a dot, and clearly explain why, constraints, invariants, or non-obvious behavior for a junior developer.
- Any jargon or domain-specific term should be explained within parenthesis.
- Function logic organized into small, focused blocks (<= 6-7 lines each) with concise explanatory comments.
- Positional arguments preferred when calling functions (ours and third-party alike) wherever supported by the callee signature.
- Function calls whose arguments do not fit on one line split arguments onto separate lines, one per line.
- Plain dashes (`-`) instead of em dashes everywhere in code, comments, and documentation.
