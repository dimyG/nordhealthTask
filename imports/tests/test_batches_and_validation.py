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
