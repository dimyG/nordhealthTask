# Idempotent Bulk Import Service (Part 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a standalone Python, Django, Django REST Framework (DRF), and SQLite (WAL mode) HTTP bulk import service for multi-clinic veterinary clients and patients that satisfies all five requirements from Part 1 of `tse-case-study-idempotent-bulk-import.pdf`.

**Architecture:** A single lightweight Django project (`config/`) and one app (`imports/`) using DRF built-ins (`DefaultRouter`, `GenericViewSet` with `ListModelMixin` and `CreateModelMixin`, `@action`, built-in `Serializer` fields, and default exception handling) layered over a deep service module (`imports/services.py`). Each record runs inside its own short `BEGIN IMMEDIATE` atomic transaction against SQLite configured with WAL mode, `busy_timeout=20000`, and database-level `UNIQUE(clinic_id, source_id)` constraints, guaranteeing zero duplicates, safe sequential/concurrent retries, and timestamp-guarded delta updates.

**Tech Stack:** Python 3.14, Django (>=5.2), Django REST Framework (>=3.15), SQLite 3 (WAL mode).

**Spec:** `docs/superpowers/specs/2026-12-22-idempotent-bulk-import-design.md`

## Global Constraints

- Follow every rule in `AGENTS.md` and `D:\Projects\nordhealthTask\AGENTS.md`:
  - Every class and function has a docstring that is clear and simple for a new junior user to understand, with `:param`, `:return`, and `:raises` explanations.
  - Comments start with a capital letter and end with a dot.
  - Comments explain why, constraints, invariants, and non-obvious behavior simply enough for a junior developer to understand.
  - Any jargon or domain-specific term in comments or docstrings is explained within parenthesis.
  - Organize function logic into small, focused blocks (<= 6-7 lines each) with a concise comment explaining each block's purpose.
  - Prefer positional arguments when calling any function (ours and third-party alike) wherever the callee accepts positional arguments; use keyword arguments only where required (`**kwargs` or keyword-only parameters such as Django ORM queries and DRF field options).
  - If function arguments do not fit on one line, split them onto separate lines, one per line.
  - Never use the em dash; always use plain dash `-`.
- Use DRF built-in functionality wherever possible instead of custom HTTP, routing, exception, or validation logic.
- No message broker (no RabbitMQ/Celery); no out-of-scope features (owners after/with patients, throttling, multi-day progress reporting).
- SQLite runs with `timeout: 20`, `transaction_mode: "IMMEDIATE"`, `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA busy_timeout=20000`, `PRAGMA foreign_keys=ON`, and file-backed `TEST.NAME` (`BASE_DIR / "test_db.sqlite3"`).
- `source_updated_at` is mandatory on every client and patient record and arrives as a UTC Unix timestamp (finite non-negative `int` or `float`, rejecting `bool`, `str`, `None`, `NaN`, `inf`).
- Do NOT add `.select_for_update()` (explicitly kept out per spec review).
- Note: Workspace is not currently a git repo; commit steps apply only if git has been initialized.

## Review Focus

- **Malformed JSON or non-object JSON roots (`null`, `[]`, `"abc"`) on bulk endpoints:** Must return DRF's `400 Bad Request` cleanly, never `500 Internal Server Error` (pinned in Task 2).
- **Whitespace padding and whitespace-only strings (`"   "`, `" legacy-c-1 "`, `" ANNA@Example.com "`):** Whitespace-only required strings fail with `validation_error`; padded strings and mixed-case emails normalize so resends match existing records as `already_existed` (pinned in Task 2).
- **Sub-second float Unix timestamps and out-of-range epoch values (`1736500000.5` vs `1736500000`, `1e20`, `-1`, `True`):** Sub-second floats compare accurately without truncation; huge/negative/boolean timestamps fail that individual record with `validation_error` instead of raising `OverflowError`/`OSError` and crashing the batch (pinned in Task 2).
- **Non-dict items (`null`, `"bad"`, `123`, `["x"]`) mixed inside `"records"`:** Must fail only those items with `validation_error` and `source_id: null` while valid records in the same batch still succeed (pinned in Task 2).
- **Within-batch duplicate `source_id` with newer, older, and equal-conflicting timestamps, plus Windows SQLite file-handle cleanup across threads:** Within-batch duplicates must honor the full timestamp conflict matrix, and concurrent test worker threads must call `connections.close_all()` in `finally:` so Windows test teardown never fails with locked-file errors (pinned in Task 2 and Task 4).

---

## File Structure

- `pyproject.toml`: Package metadata and dependencies (`django`, `djangorestframework`) so one command installs everything.
- `manage.py`: Django management entry point pointing to `config.settings`.
- `config/__init__.py`, `config/settings.py`, `config/urls.py`, `config/wsgi.py`: Django + DRF + SQLite configuration and `/api/` URL mounting.
- `imports/__init__.py`, `imports/apps.py`: `ImportsConfig` connecting Django's `connection_created` signal to apply SQLite pragmas.
- `imports/models.py`: `TimestampedModel`, `Clinic`, `Client`, `Patient` with `UNIQUE(clinic_id, source_id)` and `PROTECT` foreign keys.
- `imports/migrations/0001_initial.py`: Initial database migration.
- `imports/serializers.py`: `ClinicSerializer`, `UnixTimestampField`, `BulkImportRequestSerializer`, `ClientRecordSerializer`, `PatientRecordSerializer`, `RecordErrorSerializer`, `RecordResultSerializer`, `BatchSummarySerializer`, `BatchResultSerializer`.
- `imports/services.py`: Deep import module with `RecordError`, `RecordResult`, `BatchSummary`, `BatchResult` dataclasses and `import_clients(clinic, raw_records)` / `import_patients(clinic, raw_records)`.
- `imports/views.py`: `ClinicViewSet` (`CreateModelMixin`, `ListModelMixin`, `GenericViewSet`) with `@action` routes `clients/bulk` and `patients/bulk`.
- `imports/urls.py`: `DefaultRouter(trailing_slash=False)` registering `ClinicViewSet` at `clinics`.
- `imports/tests/__init__.py`, `imports/tests/test_batches_and_validation.py`, `imports/tests/test_patients_and_clinics.py`, `imports/tests/test_idempotency_and_updates.py`, `imports/tests/test_concurrency.py`: Comprehensive automated test suite proving Requirements 1-5.
- `README.md`: Setup, single-command start & test instructions, architecture & requirements overview, out-of-scope notes, AI usage notes, and next steps.

---

### Task 1: Project Scaffolding, SQLite Pragmas, Data Schema & Clinic API

**Files:**
- Create: `pyproject.toml`
- Create: `manage.py`
- Create: `config/__init__.py`
- Create: `config/settings.py`
- Create: `config/urls.py`
- Create: `config/wsgi.py`
- Create: `imports/__init__.py`
- Create: `imports/apps.py`
- Create: `imports/models.py`
- Create: `imports/migrations/0001_initial.py` (generated via `makemigrations`)
- Create: `imports/serializers.py`
- Create: `imports/views.py`
- Create: `imports/urls.py`
- Create: `imports/tests/__init__.py`
- Create: `imports/tests/test_batches_and_validation.py`

**Interfaces:**
- Consumes: Django (`django.db`, `django.urls`), DRF (`rest_framework.serializers`, `rest_framework.viewsets`, `rest_framework.mixins`, `rest_framework.routers`).
- Produces:
  - Models: `TimestampedModel`, `Clinic(id, name, created_at, updated_at)`, `Client(id, clinic, source_id, first_name, last_name, email, source_updated_at, created_at, updated_at)`, `Patient(id, clinic, owner, source_id, name, species, date_of_birth, source_updated_at, created_at, updated_at)`.
  - Serializer: `ClinicSerializer(ModelSerializer)` exposing `("id", "name", "created_at", "updated_at")`.
  - ViewSet: `ClinicViewSet` mounted via `DefaultRouter(trailing_slash=False)` at `/api/clinics`.

- [ ] **Step 1: Create `pyproject.toml` and install dependencies**

Create `pyproject.toml` defining project `idempotent-bulk-import` with `requires-python = ">=3.12"`, dependencies `["django>=5.2", "djangorestframework>=3.15"]`, and `[tool.setuptools.packages.find]` with `include = ["config*", "imports*"]` (so flat-layout editable install does not conflict with `docs/`). Install into a local virtual environment (`python -m venv .venv` + `.venv\Scripts\python -m pip install -e .`) and verify `django` and `rest_framework` import cleanly on Python 3.14.

Run: `.venv\Scripts\python -c "import django, rest_framework; print(django.get_version(), rest_framework.__version__)"`
Expected: Prints Django >= 5.2 and DRF >= 3.15 without error.

- [ ] **Step 2: Create Django project files (`manage.py`, `config/*`) and `imports/apps.py`**

Create:
- `manage.py` with `DJANGO_SETTINGS_MODULE = "config.settings"`.
- `config/__init__.py` and `config/wsgi.py`.
- `config/settings.py`:
  - `INSTALLED_APPS` with Django core apps (`contenttypes`, `auth`, `staticfiles`), `"rest_framework"`, and `"imports.apps.ImportsConfig"`.
  - `REST_FRAMEWORK = {"DEFAULT_AUTHENTICATION_CLASSES": []}`.
  - `DATABASES["default"]` using `django.db.backends.sqlite3`, `NAME: BASE_DIR / "db.sqlite3"`, `OPTIONS: {"timeout": 20, "transaction_mode": "IMMEDIATE"}`, `TEST: {"NAME": BASE_DIR / "test_db.sqlite3"}`.
  - `USE_TZ = True`, `TIME_ZONE = "UTC"`, `DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"`.
- `config/urls.py` mounting `include("imports.urls")` under `"api/"`.
- `imports/__init__.py` and `imports/apps.py` defining `configure_sqlite_connection(sender, connection, **kwargs)` connected to `connection_created` inside `ImportsConfig.ready()`, executing `PRAGMA journal_mode=WAL;`, `PRAGMA synchronous=NORMAL;`, `PRAGMA busy_timeout=20000;`, and `PRAGMA foreign_keys=ON;` when `connection.vendor == "sqlite"`.

- [ ] **Step 3: Write failing tests for schema constraints, SQLite pragmas, and Clinic endpoints**

Create `imports/tests/__init__.py` and `imports/tests/test_batches_and_validation.py` with `ClinicAndInfrastructureTests(TestCase)`:
- `test_sqlite_pragmas_are_configured`: queries `PRAGMA journal_mode`, `PRAGMA foreign_keys`, `PRAGMA busy_timeout` on `connection` and asserts `("wal", 1, 20000)`.
- `test_create_and_list_clinics`: `POST /api/clinics` with `{"name": "Kettu Vet Helsinki"}` returns `201` with `id`, `name`, `created_at`, `updated_at`; `GET /api/clinics` returns `200` with a 1-element list containing that clinic.
- `test_create_clinic_rejects_blank_or_missing_name`: `POST /api/clinics` with `{}` and `{"name": "   "}` both return `400`.
- `test_client_and_patient_unique_constraints_enforce_per_clinic_uniqueness`: creating two `Client` rows with the same `(clinic, source_id)` raises `IntegrityError`, and creating two `Patient` rows with the same `(clinic, source_id)` raises `IntegrityError` (even under different owners in the same clinic).

- [ ] **Step 4: Run tests to verify they fail**

Run: `.venv\Scripts\python manage.py test imports.tests.test_batches_and_validation.ClinicAndInfrastructureTests -v 2`
Expected: FAIL (missing models, migrations, serializers, views, urls).

- [ ] **Step 5: Implement `imports/models.py`, generate migrations, and wire `ClinicSerializer`, `ClinicViewSet`, `imports/urls.py`**

- `imports/models.py`:
  - `TimestampedModel(models.Model)` (`abstract = True`) with `created_at` (`auto_now_add=True`) and `updated_at` (`auto_now=True`).
  - `Clinic(TimestampedModel)` with `name = models.CharField(max_length=255)`.
  - `Client(TimestampedModel)` with `clinic` (`PROTECT`, `related_name="clients"`), `source_id` (`255`), `first_name` (`255`), `last_name` (`255`), `email` (`EmailField(max_length=254, null=True, blank=True)`), `source_updated_at` (`DateTimeField()`), and `UniqueConstraint(fields=["clinic", "source_id"], name="uniq_client_clinic_source_id")`.
  - `Patient(TimestampedModel)` with `clinic` (`PROTECT`, `related_name="patients"`), `owner` (`ForeignKey(Client, models.PROTECT, related_name="patients")`), `source_id` (`255`), `name` (`255`), `species` (`100`), `date_of_birth` (`DateField(null=True, blank=True)`), `source_updated_at` (`DateTimeField()`), and `UniqueConstraint(fields=["clinic", "source_id"], name="uniq_patient_clinic_source_id")`.
- Generate migration: `.venv\Scripts\python manage.py makemigrations imports`
- `imports/serializers.py`: `ClinicSerializer(serializers.ModelSerializer)` with `model = Clinic`, `fields = ("id", "name", "created_at", "updated_at")`, `read_only_fields = ("id", "created_at", "updated_at")`.
- `imports/views.py`: `ClinicViewSet(mixins.CreateModelMixin, mixins.ListModelMixin, viewsets.GenericViewSet)` with `queryset = Clinic.objects.order_by("id")` and `serializer_class = ClinicSerializer`.
- `imports/urls.py`: `router = DefaultRouter(trailing_slash=False)`, `router.register("clinics", ClinicViewSet, "clinic")`, `urlpatterns = router.urls`.

- [ ] **Step 6: Run tests and verify they pass**

Run: `.venv\Scripts\python manage.py test imports.tests.test_batches_and_validation.ClinicAndInfrastructureTests -v 2`
Expected: PASS (all 4 tests OK).

- [ ] **Step 7: Commit (if git repo is initialized)**

Stage Task 1 files and commit with message `"feat: scaffold Django DRF project, SQLite WAL config, models, and clinic API"`.

---

### Task 2: Client Bulk Import - Validation, Per-Record Results, Idempotency & Timestamp Upserts

**Files:**
- Modify: `imports/serializers.py`
- Create: `imports/services.py`
- Modify: `imports/views.py`
- Modify: `imports/tests/test_batches_and_validation.py`
- Create: `imports/tests/test_idempotency_and_updates.py`

**Interfaces:**
- Consumes: `Clinic`, `Client` from `imports.models`; `ClinicViewSet` from `imports.views`.
- Produces:
  - Serializers in `imports/serializers.py`:
    - `UnixTimestampField(serializers.Field)` -> parses finite non-negative `int`/`float` (rejecting `bool`, `str`, `None`, `NaN`, `inf`, out-of-range) into timezone-aware UTC `datetime`.
    - `BulkImportRequestSerializer(serializers.Serializer)` with `records = serializers.ListField(child=serializers.JSONField(allow_null=True), allow_empty=True)`.
    - `ClientRecordSerializer(serializers.Serializer)` with `source_id`, `first_name`, `last_name`, optional `email` (normalized to lowercase or `None`), mandatory `source_updated_at` (`UnixTimestampField`).
    - `RecordErrorSerializer`, `RecordResultSerializer` (omits `"error"` key when `error is None`), `BatchSummarySerializer`, `BatchResultSerializer`.
  - Dataclasses and service interface in `imports/services.py`:
    - `RecordError(code: str, message: str)`
    - `RecordResult(index: int, source_id: str | None, status: str, id: int | None, error: RecordError | None = None)`
    - `BatchSummary(total: int, created: int, updated: int, already_existed: int, failed: int)`
    - `BatchResult(summary: BatchSummary, results: list[RecordResult])`
    - `import_clients(clinic: Clinic, raw_records: list[object]) -> BatchResult`
    - Internal shared helpers `_evaluate_existing_record(...)`, `_build_batch_result(results)`, `_extract_source_id(raw_record)`, `_format_serializer_errors(errors)` designed cleanly for reuse by Task 3 (`import_patients`).
  - Endpoint: `POST /api/clinics/<clinic_id>/clients/bulk` via `@action(detail=True, methods=["post"], url_path="clients/bulk")` on `ClinicViewSet`.

- [ ] **Step 1: Write failing tests for client batch validation, error handling, and client idempotency/update rules**

Add `ClientBulkValidationTests(TestCase)` to `imports/tests/test_batches_and_validation.py`:
- `test_bulk_clients_mixed_valid_and_invalid_batch`: sends valid client (with email), valid client (without email), missing `first_name`, whitespace-only `last_name`, invalid email, invalid `source_updated_at` (`True`, `"1736500000"`, `-1`, `1e20`, missing), and non-dict items (`None`, `"bad"`, `123`, `["x"]`) in one batch; asserts `200`, exact `summary` counts, exact input ordering of `results`, valid items `created` with integer `id` and no `"error"` key, invalid items `failed` with `id: None` and `error.code == "validation_error"`, and non-dict items have `source_id: None`.
- `test_bulk_clients_empty_batch_returns_200`: `{"records": []}` -> `200` with `total: 0` and `results: []`.
- `test_bulk_clients_envelope_and_routing_errors`: malformed JSON (`"{bad"`), JSON root `[]` / `null` / `"abc"`, missing `"records"`, `"records": "nope"` all return `400`; nonexistent `clinic_id` returns `404`; `GET` on `/api/clinics/{id}/clients/bulk` returns `405`.
- `test_bulk_clients_normalizes_whitespace_and_email`: `"  c-1  "` and `"  ANNA@Example.com  "` create client with trimmed `source_id="c-1"` and lowercased `email="anna@example.com"`, and resending `"c-1"` with `"anna@example.com"` returns `already_existed` with the same `id`.
- `test_bulk_clients_subsecond_float_timestamps`: `1736500000.25` followed by `1736500000.75` updates (`updated`), while `1736500000.5` is rejected as `stale_update`.

Create `imports/tests/test_idempotency_and_updates.py` with `ClientIdempotencyAndUpdateTests(TestCase)`:
- `test_sequential_client_retry_returns_already_existed_and_same_ids`: posting the same 3-client batch 3 times returns `created` first, `already_existed` on attempts 2 and 3, identical `id`s every time, and `Client.objects.count() == 3`.
- `test_client_optional_email_normalization_equivalence`: creating without `email`, then resending with `email: None` and `email: ""` returns `already_existed` with the same `id`.
- `test_within_batch_duplicate_clients_follow_timestamp_rules`: single batch containing same `source_id` created at `t=100`, repeated identically at `t=100` (`already_existed`), updated at `t=200` (`updated`), sent stale at `t=150` (`failed`/`stale_update`), and sent conflicting at `t=200` (`failed`/`conflict`); asserts 1 DB row, same `id` on all 5 results, and final DB state matches `t=200`.
- `test_client_newer_timestamp_updates_preserving_id`: `T_in > T_stored` with changed `first_name`/`email` returns `updated`, keeps the exact same `id`, and persists new fields + `source_updated_at`.
- `test_client_stale_timestamp_fails_without_modifying_db`: `T_in < T_stored` with different data returns `failed`, `error.code == "stale_update"`, existing `id`, and DB row remains unchanged.
- `test_client_equal_timestamp_conflict_fails_without_modifying_db`: `T_in == T_stored` with different data returns `failed`, `error.code == "conflict"`, existing `id`, and DB row remains unchanged.
- `test_client_revert_a_b_a_monotonicity`: create A at `t=100`, send A at `t=200` -> `already_existed` (advances stored `source_updated_at` to `200`), then send B at `t=150` -> `failed` (`stale_update`) and DB still holds A.
- `test_client_integrity_error_recovery_returns_winner_id`: patch the initial lookup inside `services.py` to return `None` once for an already-existing client so SQLite's real `UNIQUE(clinic_id, source_id)` raises `IntegrityError` on `create()`; assert the service recovers cleanly and returns `already_existed` with the existing client's `id`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python manage.py test imports.tests.test_batches_and_validation imports.tests.test_idempotency_and_updates -v 2`
Expected: FAIL (missing bulk endpoint, serializers, and `imports.services`).

- [ ] **Step 3: Implement DRF serializers in `imports/serializers.py`**

Add:
- `UnixTimestampField(serializers.Field)`: `to_internal_value` checks `isinstance(data, (int, float)) and not isinstance(data, bool) and math.isfinite(data) and data >= 0`, calls `datetime.fromtimestamp(data, timezone.utc)` catching `(OverflowError, OSError, ValueError)` and raising `serializers.ValidationError`.
- `BulkImportRequestSerializer(serializers.Serializer)` with `records = serializers.ListField(child=serializers.JSONField(allow_null=True), allow_empty=True)`.
- `ClientRecordSerializer(serializers.Serializer)` with DRF built-in `CharField`, `EmailField(max_length=254, required=False, allow_null=True, allow_blank=True, default=None)` (+ `validate_email` lowercasing and converting `""` -> `None`), and `source_updated_at = UnixTimestampField()`.
- `RecordErrorSerializer`, `RecordResultSerializer` (pops `"error"` in `to_representation` when `error is None`), `BatchSummarySerializer`, `BatchResultSerializer`.

- [ ] **Step 4: Implement `imports/services.py` (client import engine) and wire `bulk_clients` action in `imports/views.py`**

In `imports/services.py`:
- Define `RecordError`, `RecordResult`, `BatchSummary`, `BatchResult` dataclasses and status/error constants.
- Implement `_evaluate_existing_record(existing, fields_match, incoming_ts, apply_update)`:
  - If `fields_match`: if `incoming_ts > existing.source_updated_at`, update only `source_updated_at` and save; return `already_existed` with `existing.id`.
  - If `incoming_ts > existing.source_updated_at`: invoke `apply_update()`, return `updated` with `existing.id`.
  - If `incoming_ts < existing.source_updated_at`: return `failed` (`stale_update`) with `existing.id`.
  - Otherwise (`incoming_ts == existing.source_updated_at`): return `failed` (`conflict`) with `existing.id`.
- Implement `import_clients(clinic, raw_records)`:
  - Validate each raw item with `ClientRecordSerializer(data=raw_record)` before opening a DB transaction; invalid items immediately become `RecordResult(..., "failed", None, RecordError("validation_error", ...))`.
  - Process each valid record inside its own `with transaction.atomic():` via `_upsert_client(clinic, index, validated_data)`: look up `Client.objects.filter(clinic=clinic, source_id=source_id).first()`; if found, delegate to `_evaluate_existing_record(...)`; if not found, `Client.objects.create(...)` returning `created`.
  - Catch `IntegrityError` outside `with transaction.atomic():` and retry once in a fresh `with transaction.atomic():` to fetch the winning row and evaluate `_evaluate_existing_record(...)`.
- In `imports/views.py`, add `@action(detail=True, methods=["post"], url_path="clients/bulk")` `bulk_clients(self, request, pk=None)`: calls `self.get_object()`, validates `request.data` via `BulkImportRequestSerializer` with `is_valid(raise_exception=True)`, calls `import_clients(clinic, records)`, serializes via `BatchResultSerializer`, and returns `Response(output_serializer.data, status.HTTP_200_OK)`.

- [ ] **Step 5: Run tests and verify they pass**

Run: `.venv\Scripts\python manage.py test imports.tests.test_batches_and_validation imports.tests.test_idempotency_and_updates -v 2`
Expected: PASS (all tests OK).

- [ ] **Step 6: Commit (if git repo is initialized)**

Stage Task 2 files and commit with message `"feat: implement client bulk import with validation, idempotency, and timestamp updates"`.

---

### Task 3: Patient Bulk Import - Owner Dependency, Multi-Clinic Isolation & Patient Upserts

**Files:**
- Modify: `imports/serializers.py`
- Modify: `imports/services.py`
- Modify: `imports/views.py`
- Create: `imports/tests/test_patients_and_clinics.py`
- Modify: `imports/tests/test_idempotency_and_updates.py`

**Interfaces:**
- Consumes: `Clinic`, `Client`, `Patient` from `imports.models`; `UnixTimestampField`, `BulkImportRequestSerializer`, `BatchResultSerializer` from `imports.serializers`; `_evaluate_existing_record`, `_build_batch_result`, `_extract_source_id`, `_format_serializer_errors` from `imports.services`.
- Produces:
  - `PatientRecordSerializer(serializers.Serializer)` in `imports/serializers.py` (`source_id`, `name`, `species`, `owner_source_id`, optional `date_of_birth` as `DateField(input_formats=["%Y-%m-%d"], required=False, allow_null=True, default=None)`, mandatory `source_updated_at` as `UnixTimestampField`).
  - `import_patients(clinic: Clinic, raw_records: list[object]) -> BatchResult` in `imports/services.py`.
  - Endpoint: `POST /api/clinics/<clinic_id>/patients/bulk` via `@action(detail=True, methods=["post"], url_path="patients/bulk")` on `ClinicViewSet`.

- [ ] **Step 1: Write failing tests for patient owner dependency, multi-clinic isolation, and patient idempotency/updates**

Create `imports/tests/test_patients_and_clinics.py` with `PatientBulkAndClinicIsolationTests(TestCase)`:
- `test_patient_batch_with_missing_owner_fails_only_that_patient`: sends 3 patients where item 1 has a missing `owner_source_id` and items 0 and 2 have existing owners; asserts `200`, items 0 and 2 are `created` with IDs, item 1 is `failed` with `id: None` and `error.code == "owner_not_found"`, and `Patient.objects.count() == 2`.
- `test_patient_cannot_reference_owner_in_another_clinic`: creates client `"c-1"` in Clinic A only, imports patient referencing `owner_source_id: "c-1"` into Clinic B -> fails with `owner_not_found`, `Patient.objects.count() == 0`.
- `test_multi_clinic_isolation_allows_same_source_ids_for_clients_and_patients`: Clinic A and Clinic B both import client `"c-1"` and patient `"p-1"` -> both succeed with distinct Provet `id`s, `Client.objects.count() == 2`, `Patient.objects.count() == 2`, and each patient links to its own clinic's client.
- `test_patient_date_of_birth_validation_and_optional_handling`: valid `"2021-05-14"`, omitted, and `None` succeed; malformed `"14-05-2021"`, `"20210514"`, and `"not-a-date"` fail with `validation_error` without blocking valid siblings.
- `test_patient_owner_transfer_valid_and_missing_new_owner`: updates existing patient's `owner_source_id` to another existing client in the same clinic at `T_in > T_stored` -> `updated` with same `id`; then attempts transfer to a nonexistent owner at an even newer timestamp -> `failed` (`owner_not_found`, `id: None`) and existing patient keeps its previous valid owner.
- `test_bulk_patients_envelope_and_clinic_not_found`: malformed envelope returns `400`, missing clinic returns `404`, empty batch returns `200` with `total: 0`.

Extend `imports/tests/test_idempotency_and_updates.py` with `PatientIdempotencyAndUpdateTests(TestCase)`:
- `test_sequential_and_within_batch_patient_idempotency`: repeated patient batch and within-batch duplicate patient both return `already_existed` with identical `id`s and 1 DB row per patient.
- `test_patient_newer_update_stale_rejection_and_equal_conflict`: verifies `updated` (same `id`), `stale_update` (unchanged DB, same `id`), `conflict` (unchanged DB, same `id`), and A -> B -> A revert monotonicity for patients.
- `test_patient_integrity_error_recovery_returns_winner_id`: patches initial patient lookup once to force a real SQLite `UNIQUE(clinic_id, source_id)` `IntegrityError` on `create()` and verifies clean recovery returning `already_existed` with the existing patient's `id`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python manage.py test imports.tests.test_patients_and_clinics imports.tests.test_idempotency_and_updates.PatientIdempotencyAndUpdateTests -v 2`
Expected: FAIL (missing `PatientRecordSerializer`, `import_patients`, and `bulk_patients` action).

- [ ] **Step 3: Implement `PatientRecordSerializer`, `import_patients`, and `bulk_patients` action**

- Add `PatientRecordSerializer(serializers.Serializer)` to `imports/serializers.py` with `source_id`, `name`, `species`, `owner_source_id` (`CharField`), `date_of_birth` (`DateField(input_formats=["%Y-%m-%d"], required=False, allow_null=True, default=None)`), and `source_updated_at` (`UnixTimestampField`).
- Add `import_patients(clinic, raw_records)` and `_upsert_patient(clinic, index, validated_data)` in `imports/services.py`:
  - Inside each record's `with transaction.atomic():`, resolve `owner = Client.objects.filter(clinic=clinic, source_id=owner_source_id).first()` FIRST; if `None`, return `failed` (`owner_not_found`, `id=None`).
  - Look up `Patient.objects.filter(clinic=clinic, source_id=source_id).first()`; if found, compare `(owner_id, name, species, date_of_birth)` via `_evaluate_existing_record(...)`; if not found, `Patient.objects.create(...)` returning `created`.
  - Wrap `IntegrityError` outside `atomic()` identically to `_upsert_client`.
- Add `@action(detail=True, methods=["post"], url_path="patients/bulk")` `bulk_patients(self, request, pk=None)` to `ClinicViewSet` in `imports/views.py`.

- [ ] **Step 4: Run full test suite so far and verify it passes**

Run: `.venv\Scripts\python manage.py test imports.tests -v 2`
Expected: PASS (all Task 1, Task 2, and Task 3 tests OK).

- [ ] **Step 5: Commit (if git repo is initialized)**

Stage Task 3 files and commit with message `"feat: implement patient bulk import with owner lookup and clinic isolation"`.

---

### Task 4: Multi-Threaded Concurrent Duplicate & Mixed-Timestamp Race Tests (Requirement 5)

**Files:**
- Create: `imports/tests/test_concurrency.py`

**Interfaces:**
- Consumes: `/api/clinics/{id}/clients/bulk` and `/api/clinics/{id}/patients/bulk` via DRF `APIClient`, `Clinic`, `Client`, `Patient`, and file-backed SQLite WAL test DB configured in `config/settings.py`.
- Produces: Proof that concurrent duplicate requests and concurrent mixed-timestamp races produce zero duplicates, zero SQLite lock / `500` errors, identical IDs across threads, and deterministic newest-timestamp final DB state.

- [ ] **Step 1: Write `imports/tests/test_concurrency.py` (`TransactionTestCase`)**

Create `ConcurrencyImportTests(TransactionTestCase)` with a small thread-runner helper `_run_concurrent_requests(url, payloads)` that:
- Uses `threading.Barrier(len(payloads))` so all worker threads construct their own `APIClient()`, wait at the barrier, and fire `POST` simultaneously.
- Wraps every worker thread body in `try ... finally: connections.close_all()` so SQLite connections close cleanly on Windows before test teardown.
- Collects `(status_code, response_json)` and re-raises any unexpected thread exception.

Add four tests:
- `test_concurrent_identical_client_batches_create_once_with_same_ids`: 8 threads simultaneously POST an identical 10-client batch -> all 8 responses are `200`, zero errors, for each of the 10 `source_id`s across the 8 responses there is exactly 1 `created` and 7 `already_existed`, all 8 responses return the exact same `id` for each `source_id`, and `Client.objects.count() == 10`.
- `test_concurrent_identical_patient_batches_create_once_with_same_ids`: pre-imports owners, then 8 threads simultaneously POST an identical 10-patient batch -> all 8 responses are `200`, exactly 1 `created` and 7 `already_existed` per `source_id`, identical `id`s across all 8 threads, and `Patient.objects.count() == 10`.
- `test_concurrent_mixed_timestamp_client_race_converges_to_newest`: 5 threads simultaneously POST the same client `source_id` with distinct `last_name` values and timestamps `100, 200, 300, 400, 500` -> all 5 responses are `200`, all 5 return the exact same `id`, `Client.objects.count() == 1`, every status is in `{"created", "updated", "failed"}` (with any failure having `error.code == "stale_update"`), and the stored `Client` row has `last_name == "Name-500"` and `source_updated_at == datetime.fromtimestamp(500, timezone.utc)`.
- `test_concurrent_mixed_timestamp_patient_race_converges_to_newest`: same 5-thread mixed-timestamp race (`100..500`) for a patient -> all 5 responses are `200`, identical `id`, `Patient.objects.count() == 1`, and stored `Patient` holds `t=500`'s data.

- [ ] **Step 2: Run concurrency tests (multiple times to verify stability and zero Windows teardown lock errors)**

Run: `.venv\Scripts\python manage.py test imports.tests.test_concurrency -v 2`
Expected: PASS (all 4 concurrent tests OK, zero `OperationalError: database is locked`, zero Windows `PermissionError` on teardown).

- [ ] **Step 3: Commit (if git repo is initialized)**

Stage Task 4 file and commit with message `"test: add multi-threaded concurrent duplicate and mixed-timestamp race tests"`.

---

### Task 5: README & Final End-to-End Verification

**Files:**
- Create: `README.md`

**Interfaces:**
- Consumes: Final tested commands and API endpoints from Tasks 1-4.
- Produces: Complete `README.md` fulfilling the brief's "What to send" checklist for Part 1.

- [ ] **Step 1: Write `README.md`**

Include concise, crystal-clear sections matching `tse-case-study-idempotent-bulk-import.pdf`:
- **Prerequisites & Installation:** Exact setup commands (`python -m venv .venv`, activate, `pip install -e .`, `python manage.py migrate`).
- **One Command to Start the Service:** `python manage.py runserver`
- **One Command to Run the Tests:** `python manage.py test`
- **Architecture & Data Schema:** Concise overview of Django + DRF + SQLite WAL (`BEGIN IMMEDIATE`, `busy_timeout`, `UNIQUE(clinic_id, source_id)` on `Client` and `Patient`, why `Patient` stores `clinic` directly, why no message broker was added for Part 1).
- **API Endpoints & Examples:** `POST /api/clinics`, `GET /api/clinics`, `POST /api/clinics/<id>/clients/bulk`, `POST /api/clinics/<id>/patients/bulk` with request/response examples.
- **How Requirements 1-5 Are Met:** Clear bullet-by-bullet mapping including the Requirement 4 timestamp-guarded upsert matrix and why A -> B -> A monotonicity is preserved.
- **Out-of-Scope Items (Production Approach):** 1-2 lines each for owners arriving after/with patients, throttling/backpressure, and multi-day progress reporting.
- **What We Would Do Next / Left Out:** PostgreSQL migration with `select_for_update()`, authentication, transactional outbox + worker/broker for post-commit notifications (Part 2), observability.
- **How AI Tools Were Used:** Brief factual note describing how AI assisted with design brainstorming, implementation planning, code generation, and test authoring, plus what design decisions and corrections were guided by the human partner.

- [ ] **Step 2: Run full Django checks, full test suite, and live HTTP smoke test**

Run: `.venv\Scripts\python manage.py check`
Expected: `System check identified no issues (0 silenced).`

Run: `.venv\Scripts\python manage.py migrate`
Expected: Applies all migrations cleanly with exit code 0.

Run: `.venv\Scripts\python manage.py test -v 2`
Expected: All tests across all 4 test modules PASS with 0 failures and 0 errors.

Run live end-to-end smoke check: start `runserver` briefly in background (or test via HTTP against a running server), `POST /api/clinics`, `POST /api/clinics/1/clients/bulk` twice (verifying `created` then `already_existed` with identical `id`), `POST /api/clinics/1/patients/bulk` with one valid owner and one missing owner (verifying partial batch success), then stop server cleanly and remove any scratch `db.sqlite3` if needed so workspace stays clean.

- [ ] **Step 3: Commit (if git repo is initialized)**

Stage `README.md` and commit with message `"docs: add README with setup, commands, architecture, and requirement coverage"`.
