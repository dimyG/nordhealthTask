"""Core bulk import service implementing per-record atomic upserts and conflict rules."""

from dataclasses import dataclass

from django.db import IntegrityError, transaction

from imports.models import Client, Patient
from imports.serializers import (
    ClientRecordSerializer,
    PatientRecordSerializer,
)

STATUS_CREATED = "created"
STATUS_UPDATED = "updated"
STATUS_ALREADY_EXISTED = "already_existed"
STATUS_FAILED = "failed"

ERROR_VALIDATION = "validation_error"
ERROR_OWNER_NOT_FOUND = "owner_not_found"
ERROR_STALE_UPDATE = "stale_update"
ERROR_CONFLICT = "conflict"


@dataclass(frozen=True)
class RecordError:
    """Structured failure reason attached to a failed batch record result.

    :param code: Machine-readable error category string.
    :param message: Human-readable explanation of why the record failed.
    :return: None.
    :raises None: Immutable dataclass definition.
    """

    code: str
    message: str


@dataclass(frozen=True)
class RecordResult:
    """Outcome of processing a single item inside a bulk import request.

    :param index: Zero-based position of the record in the incoming request array.
    :param source_id: Legacy source identifier if available, else None.
    :param status: Outcome status (created, updated, already_existed, or failed).
    :param id: Provet database primary key when the record exists, else None.
    :param error: Optional RecordError when status is failed.
    :return: None.
    :raises None: Immutable dataclass definition.
    """

    index: int
    source_id: str | None
    status: str
    id: int | None
    error: RecordError | None = None


@dataclass(frozen=True)
class BatchSummary:
    """Aggregate outcome counts for an entire bulk import batch.

    :param total: Total number of records in the request.
    :param created: Count of newly created records.
    :param updated: Count of existing records updated via newer timestamps.
    :param already_existed: Count of idempotent retries with identical fields.
    :param failed: Count of records that failed validation, owner lookup, or conflict checks.
    :return: None.
    :raises None: Immutable dataclass definition.
    """

    total: int
    created: int
    updated: int
    already_existed: int
    failed: int


@dataclass(frozen=True)
class BatchResult:
    """Complete result object returned by bulk import service entry points.

    :param summary: Aggregated BatchSummary counts.
    :param results: Ordered list of per-record RecordResult items.
    :return: None.
    :raises None: Immutable dataclass definition.
    """

    summary: BatchSummary
    results: list[RecordResult]


def _extract_source_id(raw_record):
    """Best-effort extraction of source_id from an invalid raw item for error reporting.

    :param raw_record: Arbitrary JSON item from the incoming records list.
    :return: Stripped source_id string if present and non-empty, otherwise None.
    :raises None: Safe type inspection only.
    """
    if not isinstance(
        raw_record,
        dict,
    ):
        return None

    candidate = raw_record.get("source_id")
    if isinstance(
        candidate,
        str,
    ):
        cleaned = candidate.strip()
        return cleaned if cleaned else None
    return None


def _format_serializer_errors(errors):
    """Flatten DRF serializer error structures into a concise single-line message.

    :param errors: Nested dictionary or list of DRF ErrorDetail items.
    :return: Human-readable validation error summary string.
    :raises None: String formatting only.
    """
    if isinstance(
        errors,
        dict,
    ):
        parts = []
        for field_name, detail in errors.items():
            parts.append(f"{field_name}: {_format_serializer_errors(detail)}")
        return "; ".join(parts)

    if isinstance(
        errors,
        list,
    ):
        return ", ".join(
            _format_serializer_errors(item) for item in errors
        )

    return str(errors)


def _build_batch_result(results):
    """Compute BatchSummary totals from ordered per-record results.

    :param results: List of RecordResult items produced for a batch.
    :return: BatchResult containing summary counts and the original results list.
    :raises None: In-memory counting only.
    """
    # Count each outcome category directly from the per-record results.
    created_count = sum(1 for item in results if item.status == STATUS_CREATED)
    updated_count = sum(1 for item in results if item.status == STATUS_UPDATED)
    existed_count = sum(1 for item in results if item.status == STATUS_ALREADY_EXISTED)
    failed_count = sum(1 for item in results if item.status == STATUS_FAILED)

    summary = BatchSummary(
        len(results),
        created_count,
        updated_count,
        existed_count,
        failed_count,
    )
    return BatchResult(
        summary,
        results,
    )


def _evaluate_existing_record(
    index,
    source_id,
    existing,
    fields_match,
    incoming_ts,
    apply_update,
):
    """Apply timestamp-guarded upsert rules against an already-stored database record.

    :param index: Zero-based position of the incoming record in the batch.
    :param source_id: Legacy source identifier string.
    :param existing: Existing Client or Patient model instance from the database.
    :param fields_match: Boolean indicating whether business fields equal stored values.
    :param incoming_ts: Aware UTC datetime parsed from incoming source_updated_at.
    :param apply_update: Zero-argument callable that persists updated business fields and timestamp.
    :return: RecordResult describing already_existed, updated, stale_update, or conflict.
    :raises DatabaseError: If saving an updated record fails unexpectedly.
    """
    # When business fields already match, advance timestamp if newer to preserve A->B->A monotonicity
    # The stored source_updated_at timestamp only ever moves forward in time. Assume operations in this order:
    # t=100 email A, t=200 email A, t=150 email B. If t=200 didn't update the timestamp,
    # t=150 would update the mail to B when A is the latest state.
    if fields_match:
        if incoming_ts > existing.source_updated_at:
            existing.source_updated_at = incoming_ts
            existing.save(update_fields=["source_updated_at", "updated_at"])
        return RecordResult(
            index,
            source_id,
            STATUS_ALREADY_EXISTED,
            existing.id,
        )

    # Different fields with a strictly newer timestamp represent a valid delta update.
    if incoming_ts > existing.source_updated_at:
        apply_update()
        return RecordResult(
            index,
            source_id,
            STATUS_UPDATED,
            existing.id,
        )

    # Older timestamps are stale retries that must never overwrite newer clinic data.
    if incoming_ts < existing.source_updated_at:
        return RecordResult(
            index,
            source_id,
            STATUS_FAILED,
            existing.id,
            RecordError(
                ERROR_STALE_UPDATE,
                "Incoming source_updated_at is older than the stored record.",
            ),
        )

    # Equal timestamps with different payloads cannot be ordered safely, so surface a conflict.
    return RecordResult(
        index,
        source_id,
        STATUS_FAILED,
        existing.id,
        RecordError(
            ERROR_CONFLICT,
            "Incoming data differs from the stored record with the same source_updated_at.",
        ),
    )


def _find_client(
    clinic,
    source_id,
):
    """Fetch an existing client scoped to a specific clinic and legacy source_id.

    :param clinic: Clinic model instance scoping the lookup.
    :param source_id: Legacy source identifier string.
    :return: Matching Client instance or None if not found.
    :raises DatabaseError: If querying the database fails.
    """
    return Client.objects.filter(
        clinic=clinic,
        source_id=source_id,
    ).first()


def _run_client_transaction(
    clinic,
    index,
    validated_data,
):
    """Execute one atomic transaction (all-or-nothing DB unit) to insert or evaluate a client.

    :param clinic: Target Clinic model instance.
    :param index: Zero-based position of the record in the batch.
    :param validated_data: Normalized field dictionary from ClientRecordSerializer.
    :return: RecordResult for this client record.
    :raises IntegrityError: If a concurrent insert wins the UNIQUE constraint race.
    """
    source_id = validated_data["source_id"]
    first_name = validated_data["first_name"]
    last_name = validated_data["last_name"]
    email = validated_data["email"]
    incoming_ts = validated_data["source_updated_at"]

    # Run lookup and write inside BEGIN IMMEDIATE so SQLite serializes concurrent writers cleanly.
    with transaction.atomic():
        existing = _find_client(
            clinic,
            source_id,
        )
        if existing is not None:
            fields_match = (
                existing.first_name == first_name
                and existing.last_name == last_name
                and existing.email == email
            )

            def apply_update():
                """Persist newer business fields and source_updated_at onto the existing client.

                :return: None.
                :raises DatabaseError: If saving the client row fails.
                """
                existing.first_name = first_name
                existing.last_name = last_name
                existing.email = email
                existing.source_updated_at = incoming_ts
                existing.save(
                    update_fields=[
                        "first_name",
                        "last_name",
                        "email",
                        "source_updated_at",
                        "updated_at",
                    ]
                )

            return _evaluate_existing_record(
                index,
                source_id,
                existing,
                fields_match,
                incoming_ts,
                apply_update,
            )

        # Insert the brand-new client scoped to this clinic.
        created = Client.objects.create(
            clinic=clinic,
            source_id=source_id,
            first_name=first_name,
            last_name=last_name,
            email=email,
            source_updated_at=incoming_ts,
        )
        return RecordResult(
            index,
            source_id,
            STATUS_CREATED,
            created.id,
        )


def _upsert_client(
    clinic,
    index,
    validated_data,
):
    """Insert or update a client record with IntegrityError recovery for concurrent insert races.

    :param clinic: Target Clinic model instance.
    :param index: Zero-based position of the record in the batch.
    :param validated_data: Normalized field dictionary from ClientRecordSerializer.
    :return: RecordResult for this client record.
    :raises IntegrityError: If a retry after IntegrityError still fails unexpectedly.
    """
    # Retry once in a fresh transaction if another worker inserted the same (clinic, source_id) first.
    try:
        return _run_client_transaction(
            clinic,
            index,
            validated_data,
        )
    except IntegrityError:
        return _run_client_transaction(
            clinic,
            index,
            validated_data,
        )


def _run_bulk_import(
    clinic,
    raw_records,
    serializer_class,
    upsert_fn,
):
    """Validate and upsert every item in a bulk batch independently using the given handlers.

    :param clinic: Target Clinic model instance.
    :param raw_records: List of raw JSON objects from the incoming request payload.
    :param serializer_class: DRF Serializer class used to validate each individual item.
    :param upsert_fn: Callable taking (clinic, index, validated_data) and returning RecordResult.
    :return: BatchResult containing per-record outcomes and aggregated summary counts.
    :raises DatabaseError: If an unrecoverable database failure occurs.
    """
    results = []

    # Validate and process each record independently so one failure never aborts valid siblings.
    for index, raw_record in enumerate(raw_records):
        serializer = serializer_class(data=raw_record)
        if not serializer.is_valid():
            results.append(
                RecordResult(
                    index,
                    _extract_source_id(raw_record),
                    STATUS_FAILED,
                    None,
                    RecordError(
                        ERROR_VALIDATION,
                        _format_serializer_errors(serializer.errors),
                    ),
                )
            )
            continue

        # Run the validated record in its own short atomic transaction.
        results.append(
            upsert_fn(
                clinic,
                index,
                serializer.validated_data,
            )
        )

    return _build_batch_result(results)


def import_clients(
    clinic,
    raw_records,
):
    """Validate and idempotently bulk-import client records for a clinic.

    :param clinic: Target Clinic model instance.
    :param raw_records: List of raw JSON objects from the bulk request payload.
    :return: BatchResult containing per-record statuses and summary counts.
    :raises DatabaseError: If an unrecoverable database error occurs.
    """
    return _run_bulk_import(
        clinic,
        raw_records,
        ClientRecordSerializer,
        _upsert_client,
    )


def _find_patient(
    clinic,
    source_id,
):
    """Fetch an existing patient scoped to a specific clinic and legacy source_id.

    :param clinic: Clinic model instance scoping the lookup.
    :param source_id: Legacy source identifier string.
    :return: Matching Patient instance or None if not found.
    :raises DatabaseError: If querying the database fails.
    """
    return Patient.objects.filter(
        clinic=clinic,
        source_id=source_id,
    ).first()


def _run_patient_transaction(
    clinic,
    index,
    validated_data,
):
    """Execute one atomic transaction (all-or-nothing DB unit) to insert or evaluate a patient.

    :param clinic: Target Clinic model instance.
    :param index: Zero-based position of the record in the batch.
    :param validated_data: Normalized field dictionary from PatientRecordSerializer.
    :return: RecordResult for this patient record.
    :raises IntegrityError: If a concurrent insert wins the UNIQUE constraint race.
    """
    source_id = validated_data["source_id"]
    name = validated_data["name"]
    species = validated_data["species"]
    date_of_birth = validated_data["date_of_birth"]
    owner_source_id = validated_data["owner_source_id"]
    incoming_ts = validated_data["source_updated_at"]

    # Resolve the owner within the same clinic before creating or updating the patient.
    with transaction.atomic():
        owner = _find_client(
            clinic,
            owner_source_id,
        )
        if owner is None:
            return RecordResult(
                index,
                source_id,
                STATUS_FAILED,
                None,
                RecordError(
                    ERROR_OWNER_NOT_FOUND,
                    f"Owner with source_id '{owner_source_id}' does not exist in this clinic.",
                ),
            )

        # Evaluate existing patient if present in this clinic.
        existing = _find_patient(
            clinic,
            source_id,
        )
        if existing is not None:
            fields_match = (
                existing.owner_id == owner.id
                and existing.name == name
                and existing.species == species
                and existing.date_of_birth == date_of_birth
            )

            def apply_update():
                """Persist newer business fields, owner link, and timestamp onto existing patient.

                :return: None.
                :raises DatabaseError: If saving the patient row fails.
                """
                existing.owner = owner
                existing.name = name
                existing.species = species
                existing.date_of_birth = date_of_birth
                existing.source_updated_at = incoming_ts
                existing.save(
                    update_fields=[
                        "owner",
                        "name",
                        "species",
                        "date_of_birth",
                        "source_updated_at",
                        "updated_at",
                    ]
                )

            return _evaluate_existing_record(
                index,
                source_id,
                existing,
                fields_match,
                incoming_ts,
                apply_update,
            )

        # Insert the brand-new patient linked to the verified same-clinic owner.
        created = Patient.objects.create(
            clinic=clinic,
            owner=owner,
            source_id=source_id,
            name=name,
            species=species,
            date_of_birth=date_of_birth,
            source_updated_at=incoming_ts,
        )
        return RecordResult(
            index,
            source_id,
            STATUS_CREATED,
            created.id,
        )


def _upsert_patient(
    clinic,
    index,
    validated_data,
):
    """Insert or update a patient record with IntegrityError recovery for concurrent insert races.

    :param clinic: Target Clinic model instance.
    :param index: Zero-based position of the record in the batch.
    :param validated_data: Normalized field dictionary from PatientRecordSerializer.
    :return: RecordResult for this patient record.
    :raises IntegrityError: If a retry after IntegrityError still fails unexpectedly.
    """
    # Retry once in a fresh transaction if another worker inserted the same (clinic, source_id) first.
    try:
        return _run_patient_transaction(
            clinic,
            index,
            validated_data,
        )
    except IntegrityError:
        return _run_patient_transaction(
            clinic,
            index,
            validated_data,
        )


def import_patients(
    clinic,
    raw_records,
):
    """Validate and idempotently bulk-import patient records for a clinic.

    :param clinic: Target Clinic model instance.
    :param raw_records: List of raw JSON objects from the bulk request payload.
    :return: BatchResult containing per-record statuses and summary counts.
    :raises DatabaseError: If an unrecoverable database error occurs.
    """
    return _run_bulk_import(
        clinic,
        raw_records,
        PatientRecordSerializer,
        _upsert_patient,
    )
