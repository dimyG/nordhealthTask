"""Tests for SQLite infrastructure, Clinic API endpoints, and client batch validation."""

from datetime import datetime, timezone

from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from imports.models import Client, Clinic, Patient


class ClinicAndInfrastructureTests(TestCase):
    """Verify SQLite WAL pragmas, Clinic API endpoints, and database unique constraints.

    :return: None.
    :raises AssertionError: If any infrastructure, endpoint, or constraint assertion fails.
    """

    def setUp(self):
        """Create a fresh DRF (Django REST Framework) API test client for each test.

        :return: None.
        :raises None: Standard test setup.
        """
        self.api_client = APIClient()

    def test_sqlite_pragmas_are_configured(self):
        """Ensure SQLite connections enable WAL mode, foreign keys, and busy_timeout.

        :return: None.
        :raises AssertionError: If any required SQLite PRAGMA setting is missing.
        """
        # Query the active SQLite connection directly to confirm signal hook ran.
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode;")
            journal_mode = cursor.fetchone()[0]
            cursor.execute("PRAGMA foreign_keys;")
            foreign_keys = cursor.fetchone()[0]
            cursor.execute("PRAGMA busy_timeout;")
            busy_timeout = cursor.fetchone()[0]

        self.assertEqual(
            journal_mode.lower(),
            "wal",
        )
        self.assertEqual(
            foreign_keys,
            1,
        )
        self.assertEqual(
            busy_timeout,
            20000,
        )

    def test_create_and_list_clinics(self):
        """Ensure POST creates a clinic with timestamps and GET lists all clinics.

        :return: None.
        :raises AssertionError: If status codes or serialized clinic fields do not match.
        """
        # Create a clinic through the DRF ViewSet endpoint.
        create_response = self.api_client.post(
            "/api/clinics",
            {"name": "Kettu Vet Helsinki"},
            format="json",
        )
        self.assertEqual(
            create_response.status_code,
            201,
        )
        created_data = create_response.json()
        self.assertEqual(
            created_data["name"],
            "Kettu Vet Helsinki",
        )
        self.assertIn(
            "id",
            created_data,
        )
        self.assertIn(
            "created_at",
            created_data,
        )
        self.assertIn(
            "updated_at",
            created_data,
        )

        # List clinics and verify the created clinic appears.
        list_response = self.api_client.get("/api/clinics")
        self.assertEqual(
            list_response.status_code,
            200,
        )
        clinics = list_response.json()
        self.assertEqual(
            len(clinics),
            1,
        )
        self.assertEqual(
            clinics[0]["id"],
            created_data["id"],
        )

    def test_create_clinic_rejects_blank_or_missing_name(self):
        """Ensure missing or whitespace-only clinic names are rejected with HTTP 400.

        :return: None.
        :raises AssertionError: If invalid clinic payloads do not return 400 Bad Request.
        """
        empty_response = self.api_client.post(
            "/api/clinics",
            {},
            format="json",
        )
        blank_response = self.api_client.post(
            "/api/clinics",
            {"name": "   "},
            format="json",
        )
        self.assertEqual(
            empty_response.status_code,
            400,
        )
        self.assertEqual(
            blank_response.status_code,
            400,
        )

    def test_client_and_patient_unique_constraints_enforce_per_clinic_uniqueness(self):
        """Ensure DB UNIQUE constraints block duplicate (clinic, source_id) rows.

        :return: None.
        :raises AssertionError: If duplicate client or patient inserts do not raise IntegrityError.
        """
        # Create one clinic and two distinct owners so we can test patient uniqueness across owners.
        clinic = Clinic.objects.create(name="Kettu Vet Espoo")
        sample_ts = datetime.fromtimestamp(
            1736500000,
            timezone.utc,
        )
        owner_a = Client.objects.create(
            clinic=clinic,
            source_id="c-1",
            first_name="Anna",
            last_name="Korhonen",
            email=None,
            source_updated_at=sample_ts,
        )
        owner_b = Client.objects.create(
            clinic=clinic,
            source_id="c-2",
            first_name="Mikko",
            last_name="Virtanen",
            email=None,
            source_updated_at=sample_ts,
        )

        # Duplicate client source_id in the same clinic must fail at the database level.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Client.objects.create(
                    clinic=clinic,
                    source_id="c-1",
                    first_name="Anna",
                    last_name="Duplicate",
                    email=None,
                    source_updated_at=sample_ts,
                )

        # Create initial patient under owner_a, then verify duplicate source_id under owner_b fails.
        Patient.objects.create(
            clinic=clinic,
            owner=owner_a,
            source_id="p-1",
            name="Musti",
            species="dog",
            date_of_birth=None,
            source_updated_at=sample_ts,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Patient.objects.create(
                    clinic=clinic,
                    owner=owner_b,
                    source_id="p-1",
                    name="Musti",
                    species="dog",
                    date_of_birth=None,
                    source_updated_at=sample_ts,
                )


class ClientBulkValidationTests(TestCase):
    """Verify client bulk endpoint envelope handling, field validation, and partial batch success.

    :return: None.
    :raises AssertionError: If any validation or batch status assertion fails.
    """

    def setUp(self):
        """Create a test clinic and DRF API client before each test.

        :return: None.
        :raises None: Standard test setup.
        """
        self.api_client = APIClient()
        self.clinic = Clinic.objects.create(name="Kettu Vet Tampere")
        self.bulk_url = f"/api/clinics/{self.clinic.id}/clients/bulk"

    def test_bulk_clients_mixed_valid_and_invalid_batch(self):
        """Ensure malformed items fail individually while valid items in the batch succeed.

        :return: None.
        :raises AssertionError: If per-record statuses, ordering, or summary counts mismatch.
        """
        # Build a mixed batch covering valid records, invalid fields, bad timestamps, and non-dicts.
        payload = {
            "records": [
                {
                    "source_id": "c-valid-1",
                    "first_name": "Anna",
                    "last_name": "Korhonen",
                    "email": "anna@example.com",
                    "source_updated_at": 1736500000,
                },
                {
                    "source_id": "c-valid-2",
                    "first_name": "Mikko",
                    "last_name": "Virtanen",
                    "source_updated_at": 1736500000,
                },
                {
                    "source_id": "c-missing-first",
                    "last_name": "Test",
                    "source_updated_at": 1736500000,
                },
                {
                    "source_id": "c-blank-last",
                    "first_name": "Test",
                    "last_name": "   ",
                    "source_updated_at": 1736500000,
                },
                {
                    "source_id": "c-bad-email",
                    "first_name": "Test",
                    "last_name": "User",
                    "email": "not-an-email",
                    "source_updated_at": 1736500000,
                },
                {
                    "source_id": "c-bool-ts",
                    "first_name": "Test",
                    "last_name": "User",
                    "source_updated_at": True,
                },
                {
                    "source_id": "c-str-ts",
                    "first_name": "Test",
                    "last_name": "User",
                    "source_updated_at": "1736500000",
                },
                {
                    "source_id": "c-neg-ts",
                    "first_name": "Test",
                    "last_name": "User",
                    "source_updated_at": -1,
                },
                {
                    "source_id": "c-huge-ts",
                    "first_name": "Test",
                    "last_name": "User",
                    "source_updated_at": 1e20,
                },
                {
                    "source_id": "c-missing-ts",
                    "first_name": "Test",
                    "last_name": "User",
                },
                None,
                "bad",
                123,
                ["x"],
            ]
        }

        response = self.api_client.post(
            self.bulk_url,
            payload,
            format="json",
        )
        self.assertEqual(
            response.status_code,
            200,
        )
        body = response.json()

        # Verify summary totals match 2 valid and 12 invalid items.
        self.assertEqual(
            body["summary"],
            {
                "total": 14,
                "created": 2,
                "updated": 0,
                "already_existed": 0,
                "failed": 12,
            },
        )
        results = body["results"]
        self.assertEqual(
            len(results),
            14,
        )

        # Verify valid items succeeded with assigned DB IDs and no error object.
        for idx in (0, 1):
            self.assertEqual(
                results[idx]["index"],
                idx,
            )
            self.assertEqual(
                results[idx]["status"],
                "created",
            )
            self.assertIsInstance(
                results[idx]["id"],
                int,
            )
            self.assertNotIn(
                "error",
                results[idx],
            )

        # Verify every invalid record failed with validation_error and null ID.
        for idx in range(2, 14):
            self.assertEqual(
                results[idx]["index"],
                idx,
            )
            self.assertEqual(
                results[idx]["status"],
                "failed",
            )
            self.assertIsNone(results[idx]["id"])
            self.assertEqual(
                results[idx]["error"]["code"],
                "validation_error",
            )

        # Non-dict records cannot supply a source_id.
        for idx in range(10, 14):
            self.assertIsNone(results[idx]["source_id"])

        self.assertEqual(
            Client.objects.count(),
            2,
        )

    def test_bulk_clients_empty_batch_returns_200(self):
        """Ensure an empty records list returns 200 OK with zeroed summary counts.

        :return: None.
        :raises AssertionError: If empty batch handling fails.
        """
        response = self.api_client.post(
            self.bulk_url,
            {"records": []},
            format="json",
        )
        self.assertEqual(
            response.status_code,
            200,
        )
        self.assertEqual(
            response.json(),
            {
                "summary": {
                    "total": 0,
                    "created": 0,
                    "updated": 0,
                    "already_existed": 0,
                    "failed": 0,
                },
                "results": [],
            },
        )

    def test_bulk_clients_envelope_and_routing_errors(self):
        """Ensure malformed JSON, bad envelopes, missing clinics, and bad HTTP methods fail cleanly.

        :return: None.
        :raises AssertionError: If DRF error status codes do not match 400, 404, or 405.
        """
        # Malformed raw JSON must return 400.
        bad_json_response = self.api_client.post(
            self.bulk_url,
            "{bad",
            content_type="application/json",
        )
        self.assertEqual(
            bad_json_response.status_code,
            400,
        )

        # Non-dict roots and invalid records fields must return 400.
        for bad_body in (
            "[]",
            "null",
            '"abc"',
            "{}",
            '{"records": "nope"}',
        ):
            bad_env_response = self.api_client.post(
                self.bulk_url,
                bad_body,
                content_type="application/json",
            )
            self.assertEqual(
                bad_env_response.status_code,
                400,
            )

        # Unknown clinic ID must return 404.
        missing_clinic_response = self.api_client.post(
            "/api/clinics/99999/clients/bulk",
            {"records": []},
            format="json",
        )
        self.assertEqual(
            missing_clinic_response.status_code,
            404,
        )

        # GET on a POST-only bulk route must return 405.
        wrong_method_response = self.api_client.get(self.bulk_url)
        self.assertEqual(
            wrong_method_response.status_code,
            405,
        )

    def test_bulk_clients_normalizes_whitespace_and_email(self):
        """Ensure padded strings and mixed-case emails normalize consistently across retries.

        :return: None.
        :raises AssertionError: If normalized values or retry idempotency fail.
        """
        first_response = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "  c-1  ",
                        "first_name": "  Anna  ",
                        "last_name": "  Korhonen  ",
                        "email": "  ANNA@Example.com  ",
                        "source_updated_at": 1736500000,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            first_response.status_code,
            200,
        )
        first_id = first_response.json()["results"][0]["id"]

        # Stored row should hold trimmed strings and lowercase email.
        stored = Client.objects.get(id=first_id)
        self.assertEqual(
            stored.source_id,
            "c-1",
        )
        self.assertEqual(
            stored.email,
            "anna@example.com",
        )

        # Resending canonical lowercase values must match as already_existed.
        second_response = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-1",
                        "first_name": "Anna",
                        "last_name": "Korhonen",
                        "email": "anna@example.com",
                        "source_updated_at": 1736500000,
                    }
                ]
            },
            format="json",
        )
        second_result = second_response.json()["results"][0]
        self.assertEqual(
            second_result["status"],
            "already_existed",
        )
        self.assertEqual(
            second_result["id"],
            first_id,
        )

    def test_bulk_clients_subsecond_float_timestamps(self):
        """Ensure sub-second float timestamps compare accurately without integer truncation.

        :return: None.
        :raises AssertionError: If fractional timestamps are truncated or compared incorrectly.
        """
        self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-float",
                        "first_name": "Anna",
                        "last_name": "V1",
                        "source_updated_at": 1736500000.25,
                    }
                ]
            },
            format="json",
        )

        # Fractional increment 0.75 > 0.25 must update the record.
        newer_response = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-float",
                        "first_name": "Anna",
                        "last_name": "V2",
                        "source_updated_at": 1736500000.75,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            newer_response.json()["results"][0]["status"],
            "updated",
        )

        # Intermediate 0.5 < 0.75 must be rejected as stale_update.
        stale_response = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-float",
                        "first_name": "Anna",
                        "last_name": "V1_5",
                        "source_updated_at": 1736500000.5,
                    }
                ]
            },
            format="json",
        )
        stale_result = stale_response.json()["results"][0]
        self.assertEqual(
            stale_result["status"],
            "failed",
        )
        self.assertEqual(
            stale_result["error"]["code"],
            "stale_update",
        )
