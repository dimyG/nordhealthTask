"""DRF (Django REST Framework) serializers for clinic, client, and bulk import payloads."""

from datetime import datetime, timezone
import math

from rest_framework import serializers

from imports.models import Clinic


class ClinicSerializer(serializers.ModelSerializer):
    """Serializer (JSON-to-model validator and formatter) for Clinic objects.

    :return: None.
    :raises None: Standard DRF ModelSerializer class.
    """

    class Meta:
        """Metadata linking ClinicSerializer to the Clinic model and its fields.

        :return: None.
        :raises None: Metadata container only.
        """

        model = Clinic
        fields = (
            "id",
            "name",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "created_at",
            "updated_at",
        )


class UnixTimestampField(serializers.Field):
    """Custom DRF field converting finite non-negative Unix seconds into UTC datetimes.

    :return: None.
    :raises None: Standard DRF Field subclass.
    """

    def to_internal_value(
        self,
        data,
    ):
        """Validate a numeric UTC Unix timestamp (seconds since 1970) and return a UTC datetime.

        :param data: Raw JSON value supplied for the timestamp field.
        :return: Timezone-aware datetime object in UTC (Coordinated Universal Time).
        :raises serializers.ValidationError: If data is not a valid non-negative finite epoch timestamp.
        """
        # Reject booleans explicitly because bool is a subclass of int in Python.
        is_valid_number = (
            isinstance(
                data,
                (int, float),
            )
            and not isinstance(
                data,
                bool,
            )
            and math.isfinite(data)
            and data >= 0
        )
        if not is_valid_number:
            raise serializers.ValidationError(
                "Must be a non-negative Unix timestamp number in UTC.",
            )

        # Convert epoch seconds into an aware UTC datetime, catching OS (operating system) range errors.
        try:
            return datetime.fromtimestamp(
                data,
                timezone.utc,
            )
        except (OverflowError, OSError, ValueError) as exc:
            raise serializers.ValidationError(
                "Unix timestamp is out of valid datetime range.",
            ) from exc

    def to_representation(
        self,
        value,
    ):
        """Serialize a UTC datetime back into Unix epoch seconds if rendered.

        :param value: Datetime instance or None.
        :return: Float Unix timestamp in seconds, or None.
        :raises None: Attribute access on datetime.
        """
        if value is None:
            return None
        return value.timestamp()


class BulkImportRequestSerializer(serializers.Serializer):
    """Envelope validator ensuring the top-level request contains a JSON list named records.

    :return: None.
    :raises None: Standard DRF Serializer subclass.
    """

    # Allow arbitrary JSON items here so individual bad records fail per-item in the service layer.
    records = serializers.ListField(
        child=serializers.JSONField(allow_null=True),
        allow_empty=True,
    )


class ClientRecordSerializer(serializers.Serializer):
    """Per-record validator and normalizer for incoming client (pet owner) records.

    :return: None.
    :raises None: Standard DRF Serializer subclass.
    """

    source_id = serializers.CharField(
        max_length=255,
        trim_whitespace=True,
        allow_blank=False,
    )
    first_name = serializers.CharField(
        max_length=255,
        trim_whitespace=True,
        allow_blank=False,
    )
    last_name = serializers.CharField(
        max_length=255,
        trim_whitespace=True,
        allow_blank=False,
    )
    email = serializers.EmailField(
        max_length=254,
        required=False,
        allow_null=True,
        allow_blank=True,
        default=None,
    )
    source_updated_at = UnixTimestampField()

    def validate_email(
        self,
        value,
    ):
        """Normalize optional email addresses to lowercase or None for blank values.

        :param value: Validated email string or None from DRF's EmailField.
        :return: Lowercased email string, or None when omitted or blank.
        :raises None: Normalization only after EmailField validation.
        """
        # Treat blank strings identically to omitted/null emails so retries match consistently.
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        return cleaned.lower()


class PatientRecordSerializer(serializers.Serializer):
    """Per-record validator and normalizer for incoming patient (animal) records.

    :return: None.
    :raises None: Standard DRF Serializer subclass.
    """

    source_id = serializers.CharField(
        max_length=255,
        trim_whitespace=True,
        allow_blank=False,
    )
    name = serializers.CharField(
        max_length=255,
        trim_whitespace=True,
        allow_blank=False,
    )
    species = serializers.CharField(
        max_length=100,
        trim_whitespace=True,
        allow_blank=False,
    )
    owner_source_id = serializers.CharField(
        max_length=255,
        trim_whitespace=True,
        allow_blank=False,
    )
    date_of_birth = serializers.DateField(
        input_formats=["%Y-%m-%d"],
        required=False,
        allow_null=True,
        default=None,
    )
    source_updated_at = UnixTimestampField()


class RecordErrorSerializer(serializers.Serializer):
    """Output serializer for per-record failure details (error code and message).

    :return: None.
    :raises None: Standard DRF Serializer subclass.
    """

    code = serializers.CharField()
    message = serializers.CharField()


class RecordResultSerializer(serializers.Serializer):
    """Output serializer for a single record's outcome inside a bulk import response.

    :return: None.
    :raises None: Standard DRF Serializer subclass.
    """

    index = serializers.IntegerField()
    source_id = serializers.CharField(allow_null=True)
    status = serializers.CharField()
    id = serializers.IntegerField(allow_null=True)
    error = RecordErrorSerializer(
        required=False,
        allow_null=True,
    )

    def to_representation(
        self,
        instance,
    ):
        """Omit the error key from JSON output when the record did not fail.

        :param instance: RecordResult dataclass instance being serialized.
        :return: Dictionary representation without null error fields on non-failed items.
        :raises None: Dictionary formatting only.
        """
        representation = super().to_representation(instance)
        if representation.get("error") is None:
            representation.pop(
                "error",
                None,
            )
        return representation


class BatchSummarySerializer(serializers.Serializer):
    """Output serializer for aggregated counts across a bulk import batch.

    :return: None.
    :raises None: Standard DRF Serializer subclass.
    """

    total = serializers.IntegerField()
    created = serializers.IntegerField()
    updated = serializers.IntegerField()
    already_existed = serializers.IntegerField()
    failed = serializers.IntegerField()


class BatchResultSerializer(serializers.Serializer):
    """Top-level output serializer combining summary counts and per-record results.

    :return: None.
    :raises None: Standard DRF Serializer subclass.
    """

    summary = BatchSummarySerializer()
    results = RecordResultSerializer(many=True)
