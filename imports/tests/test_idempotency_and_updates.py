"""Tests for client and patient sequential idempotency and timestamp-guarded updates."""

from datetime import datetime, timezone
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from imports.models import Client, Clinic, Patient


class ClientIdempotencyAndUpdateTests(TestCase):
    """Verify safe client retries, within-batch duplicates, and timestamp conflict resolution.

    :return: None.
    :raises AssertionError: If any idempotency or timestamp rule fails.
    """

    def setUp(self):
        """Create a test clinic and DRF API client for each test.

        :return: None.
        :raises None: Standard test setup.
        """
        self.api_client = APIClient()
        self.clinic = Clinic.objects.create(name="Kettu Vet Turku")
        self.bulk_url = f"/api/clinics/{self.clinic.id}/clients/bulk"

    def test_sequential_client_retry_returns_already_existed_and_same_ids(self):
        """Ensure resending an identical batch returns already_existed with the same IDs.

        :return: None.
        :raises AssertionError: If IDs change or duplicate rows are created.
        """
        batch = {
            "records": [
                {
                    "source_id": "c-1",
                    "first_name": "Anna",
                    "last_name": "Korhonen",
                    "email": "anna@example.com",
                    "source_updated_at": 1736500000,
                },
                {
                    "source_id": "c-2",
                    "first_name": "Mikko",
                    "last_name": "Virtanen",
                    "source_updated_at": 1736500000,
                },
                {
                    "source_id": "c-3",
                    "first_name": "Liisa",
                    "last_name": "Nieminen",
                    "email": "liisa@example.com",
                    "source_updated_at": 1736500000,
                },
            ]
        }

        first_res = self.api_client.post(
            self.bulk_url,
            batch,
            format="json",
        )
        first_ids = [item["id"] for item in first_res.json()["results"]]
        self.assertEqual(
            [item["status"] for item in first_res.json()["results"]],
            ["created", "created", "created"],
        )

        # Retry twice and confirm same IDs and already_existed status every time.
        for _ in range(2):
            retry_res = self.api_client.post(
                self.bulk_url,
                batch,
                format="json",
            )
            retry_body = retry_res.json()
            self.assertEqual(
                [item["status"] for item in retry_body["results"]],
                ["already_existed", "already_existed", "already_existed"],
            )
            self.assertEqual(
                [item["id"] for item in retry_body["results"]],
                first_ids,
            )

        self.assertEqual(
            Client.objects.count(),
            3,
        )

    def test_client_optional_email_normalization_equivalence(self):
        """Ensure omitted email, null email, and blank email are treated identically.

        :return: None.
        :raises AssertionError: If blank or null email causes a false update or duplicate.
        """
        created_res = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-no-email",
                        "first_name": "Sami",
                        "last_name": "Laine",
                        "source_updated_at": 1736500000,
                    }
                ]
            },
            format="json",
        )
        created_id = created_res.json()["results"][0]["id"]

        for email_value in (None, ""):
            retry_res = self.api_client.post(
                self.bulk_url,
                {
                    "records": [
                        {
                            "source_id": "c-no-email",
                            "first_name": "Sami",
                            "last_name": "Laine",
                            "email": email_value,
                            "source_updated_at": 1736500000,
                        }
                    ]
                },
                format="json",
            )
            result = retry_res.json()["results"][0]
            self.assertEqual(
                result["status"],
                "already_existed",
            )
            self.assertEqual(
                result["id"],
                created_id,
            )

    def test_within_batch_duplicate_clients_follow_timestamp_rules(self):
        """Ensure duplicate source_id items in one batch follow the timestamp conflict matrix.

        :return: None.
        :raises AssertionError: If within-batch duplicates produce extra rows or wrong statuses.
        """
        response = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-dup",
                        "first_name": "Anna",
                        "last_name": "V1",
                        "source_updated_at": 100,
                    },
                    {
                        "source_id": "c-dup",
                        "first_name": "Anna",
                        "last_name": "V1",
                        "source_updated_at": 100,
                    },
                    {
                        "source_id": "c-dup",
                        "first_name": "Anna",
                        "last_name": "V2",
                        "source_updated_at": 200,
                    },
                    {
                        "source_id": "c-dup",
                        "first_name": "Anna",
                        "last_name": "Stale",
                        "source_updated_at": 150,
                    },
                    {
                        "source_id": "c-dup",
                        "first_name": "Anna",
                        "last_name": "Conflict",
                        "source_updated_at": 200,
                    },
                ]
            },
            format="json",
        )
        results = response.json()["results"]
        self.assertEqual(
            [item["status"] for item in results],
            ["created", "already_existed", "updated", "failed", "failed"],
        )
        self.assertEqual(
            results[3]["error"]["code"],
            "stale_update",
        )
        self.assertEqual(
            results[4]["error"]["code"],
            "conflict",
        )
        self.assertEqual(
            len({item["id"] for item in results}),
            1,
        )
        self.assertEqual(
            Client.objects.count(),
            1,
        )
        self.assertEqual(
            Client.objects.get().last_name,
            "V2",
        )

    def test_client_newer_timestamp_updates_preserving_id(self):
        """Ensure a newer source_updated_at updates changed fields while preserving ID.

        :return: None.
        :raises AssertionError: If ID changes or fields fail to update.
        """
        res1 = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-upd",
                        "first_name": "Anna",
                        "last_name": "Old",
                        "email": "old@example.com",
                        "source_updated_at": 100,
                    }
                ]
            },
            format="json",
        )
        client_id = res1.json()["results"][0]["id"]

        res2 = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-upd",
                        "first_name": "Anna-Maria",
                        "last_name": "New",
                        "email": "new@example.com",
                        "source_updated_at": 200,
                    }
                ]
            },
            format="json",
        )
        res2_item = res2.json()["results"][0]
        self.assertEqual(
            res2_item["status"],
            "updated",
        )
        self.assertEqual(
            res2_item["id"],
            client_id,
        )

        stored = Client.objects.get(id=client_id)
        self.assertEqual(
            stored.first_name,
            "Anna-Maria",
        )
        self.assertEqual(
            stored.last_name,
            "New",
        )
        self.assertEqual(
            stored.email,
            "new@example.com",
        )
        self.assertEqual(
            stored.source_updated_at,
            datetime.fromtimestamp(
                200,
                timezone.utc,
            ),
        )

    def test_client_stale_timestamp_fails_without_modifying_db(self):
        """Ensure an older source_updated_at returns stale_update and leaves DB untouched.

        :return: None.
        :raises AssertionError: If stale data overwrites newer stored data.
        """
        res1 = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-stale",
                        "first_name": "Anna",
                        "last_name": "Current",
                        "source_updated_at": 200,
                    }
                ]
            },
            format="json",
        )
        client_id = res1.json()["results"][0]["id"]

        res2 = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-stale",
                        "first_name": "Anna",
                        "last_name": "OlderRetry",
                        "source_updated_at": 100,
                    }
                ]
            },
            format="json",
        )
        res2_item = res2.json()["results"][0]
        self.assertEqual(
            res2_item["status"],
            "failed",
        )
        self.assertEqual(
            res2_item["id"],
            client_id,
        )
        self.assertEqual(
            res2_item["error"]["code"],
            "stale_update",
        )
        self.assertEqual(
            Client.objects.get(id=client_id).last_name,
            "Current",
        )

    def test_client_equal_timestamp_conflict_fails_without_modifying_db(self):
        """Ensure changed fields with an equal source_updated_at fail with conflict.

        :return: None.
        :raises AssertionError: If conflicting same-timestamp data overwrites stored data.
        """
        res1 = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-conf",
                        "first_name": "Anna",
                        "last_name": "First",
                        "source_updated_at": 200,
                    }
                ]
            },
            format="json",
        )
        client_id = res1.json()["results"][0]["id"]

        res2 = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-conf",
                        "first_name": "Anna",
                        "last_name": "Different",
                        "source_updated_at": 200,
                    }
                ]
            },
            format="json",
        )
        res2_item = res2.json()["results"][0]
        self.assertEqual(
            res2_item["status"],
            "failed",
        )
        self.assertEqual(
            res2_item["id"],
            client_id,
        )
        self.assertEqual(
            res2_item["error"]["code"],
            "conflict",
        )
        self.assertEqual(
            Client.objects.get(id=client_id).last_name,
            "First",
        )

    def test_client_revert_a_b_a_monotonicity(self):
        """Ensure identical fields with a newer timestamp advance stored source_updated_at.

        :return: None.
        :raises AssertionError: If delayed intermediate B overwrites reverted A.
        """
        # Import state A at t=100, then receive state A again at t=200 (A -> B -> A revert).
        self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-rev",
                        "first_name": "Anna",
                        "last_name": "StateA",
                        "source_updated_at": 100,
                    }
                ]
            },
            format="json",
        )
        res_200 = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-rev",
                        "first_name": "Anna",
                        "last_name": "StateA",
                        "source_updated_at": 200,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            res_200.json()["results"][0]["status"],
            "already_existed",
        )

        # Delayed intermediate B at t=150 must now be rejected as stale_update.
        res_150 = self.api_client.post(
            self.bulk_url,
            {
                "records": [
                    {
                        "source_id": "c-rev",
                        "first_name": "Anna",
                        "last_name": "StateB",
                        "source_updated_at": 150,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            res_150.json()["results"][0]["status"],
            "failed",
        )
        self.assertEqual(
            res_150.json()["results"][0]["error"]["code"],
            "stale_update",
        )
        self.assertEqual(
            Client.objects.get(
                clinic=self.clinic,
                source_id="c-rev",
            ).last_name,
            "StateA",
        )

    def test_client_integrity_error_recovery_returns_winner_id(self):
        """Ensure hitting DB UNIQUE IntegrityError on create recovers cleanly with winner ID.

        :return: None.
        :raises AssertionError: If IntegrityError recovery fails to return the existing ID.
        """
        sample_ts = datetime.fromtimestamp(
            1736500000,
            timezone.utc,
        )
        existing = Client.objects.create(
            clinic=self.clinic,
            source_id="c-race",
            first_name="Anna",
            last_name="Korhonen",
            email=None,
            source_updated_at=sample_ts,
        )

        # Simulate a concurrent insert race: first lookup returns None, triggering real DB IntegrityError.
        from imports import services

        real_find_client = services._find_client
        with patch(
            "imports.services._find_client",
            side_effect=[None, existing],
        ) as mock_find:
            response = self.api_client.post(
                self.bulk_url,
                {
                    "records": [
                        {
                            "source_id": "c-race",
                            "first_name": "Anna",
                            "last_name": "Korhonen",
                            "source_updated_at": 1736500000,
                        }
                    ]
                },
                format="json",
            )

        self.assertEqual(
            mock_find.call_count,
            2,
        )
        self.assertEqual(
            response.status_code,
            200,
        )
        result = response.json()["results"][0]
        self.assertEqual(
            result["status"],
            "already_existed",
        )
        self.assertEqual(
            result["id"],
            existing.id,
        )


class PatientIdempotencyAndUpdateTests(TestCase):
    """Verify safe patient retries, within-batch duplicates, and timestamp conflict resolution.

    :return: None.
    :raises AssertionError: If any patient idempotency or timestamp rule fails.
    """

    def setUp(self):
        """Create a clinic and owner client so patient tests can reference a valid owner.

        :return: None.
        :raises None: Standard test setup.
        """
        self.api_client = APIClient()
        self.clinic = Clinic.objects.create(name="Kettu Vet Kuopio")
        self.patients_url = f"/api/clinics/{self.clinic.id}/patients/bulk"
        self.owner = Client.objects.create(
            clinic=self.clinic,
            source_id="c-1",
            first_name="Anna",
            last_name="Korhonen",
            email=None,
            source_updated_at=datetime.fromtimestamp(
                1736500000,
                timezone.utc,
            ),
        )

    def test_sequential_and_within_batch_patient_idempotency(self):
        """Ensure repeated and within-batch duplicate patients return already_existed with same ID.

        :return: None.
        :raises AssertionError: If patient duplicates are created or IDs differ.
        """
        res1 = self.api_client.post(
            self.patients_url,
            {
                "records": [
                    {
                        "source_id": "p-1",
                        "name": "Musti",
                        "species": "dog",
                        "date_of_birth": "2021-05-14",
                        "owner_source_id": "c-1",
                        "source_updated_at": 100,
                    },
                    {
                        "source_id": "p-1",
                        "name": "Musti",
                        "species": "dog",
                        "date_of_birth": "2021-05-14",
                        "owner_source_id": "c-1",
                        "source_updated_at": 100,
                    },
                ]
            },
            format="json",
        )
        items1 = res1.json()["results"]
        self.assertEqual(
            [item["status"] for item in items1],
            ["created", "already_existed"],
        )
        self.assertEqual(
            items1[0]["id"],
            items1[1]["id"],
        )

        # Resend the same patient record in a subsequent batch.
        res2 = self.api_client.post(
            self.patients_url,
            {
                "records": [
                    {
                        "source_id": "p-1",
                        "name": "Musti",
                        "species": "dog",
                        "date_of_birth": "2021-05-14",
                        "owner_source_id": "c-1",
                        "source_updated_at": 100,
                    }
                ]
            },
            format="json",
        )
        item2 = res2.json()["results"][0]
        self.assertEqual(
            item2["status"],
            "already_existed",
        )
        self.assertEqual(
            item2["id"],
            items1[0]["id"],
        )
        self.assertEqual(
            Patient.objects.count(),
            1,
        )

    def test_patient_newer_update_stale_rejection_and_equal_conflict(self):
        """Ensure patient updates, stale rejections, equal conflicts, and A->B->A monotonicity work.

        :return: None.
        :raises AssertionError: If any patient timestamp rule fails.
        """
        res1 = self.api_client.post(
            self.patients_url,
            {
                "records": [
                    {
                        "source_id": "p-upd",
                        "name": "Musti",
                        "species": "dog",
                        "owner_source_id": "c-1",
                        "source_updated_at": 100,
                    }
                ]
            },
            format="json",
        )
        patient_id = res1.json()["results"][0]["id"]

        # Newer timestamp updates name and preserves ID.
        res_upd = self.api_client.post(
            self.patients_url,
            {
                "records": [
                    {
                        "source_id": "p-upd",
                        "name": "Musti Jr",
                        "species": "dog",
                        "owner_source_id": "c-1",
                        "source_updated_at": 200,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            res_upd.json()["results"][0]["status"],
            "updated",
        )
        self.assertEqual(
            res_upd.json()["results"][0]["id"],
            patient_id,
        )

        # Older timestamp fails with stale_update and keeps Musti Jr.
        res_stale = self.api_client.post(
            self.patients_url,
            {
                "records": [
                    {
                        "source_id": "p-upd",
                        "name": "Musti Old",
                        "species": "dog",
                        "owner_source_id": "c-1",
                        "source_updated_at": 150,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            res_stale.json()["results"][0]["error"]["code"],
            "stale_update",
        )

        # Equal timestamp with different name fails with conflict.
        res_conf = self.api_client.post(
            self.patients_url,
            {
                "records": [
                    {
                        "source_id": "p-upd",
                        "name": "Musti Conflict",
                        "species": "dog",
                        "owner_source_id": "c-1",
                        "source_updated_at": 200,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            res_conf.json()["results"][0]["error"]["code"],
            "conflict",
        )

        # A -> B -> A revert monotonicity: identical fields at t=300 advance timestamp to 300.
        res_adv = self.api_client.post(
            self.patients_url,
            {
                "records": [
                    {
                        "source_id": "p-upd",
                        "name": "Musti Jr",
                        "species": "dog",
                        "owner_source_id": "c-1",
                        "source_updated_at": 300,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            res_adv.json()["results"][0]["status"],
            "already_existed",
        )

        # Delayed t=250 must now be rejected as stale_update.
        res_delayed = self.api_client.post(
            self.patients_url,
            {
                "records": [
                    {
                        "source_id": "p-upd",
                        "name": "Musti Intermediate",
                        "species": "dog",
                        "owner_source_id": "c-1",
                        "source_updated_at": 250,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            res_delayed.json()["results"][0]["error"]["code"],
            "stale_update",
        )
        self.assertEqual(
            Patient.objects.get(id=patient_id).name,
            "Musti Jr",
        )

    def test_patient_integrity_error_recovery_returns_winner_id(self):
        """Ensure hitting DB UNIQUE IntegrityError on patient create recovers with winner ID.

        :return: None.
        :raises AssertionError: If patient IntegrityError recovery fails.
        """
        existing = Patient.objects.create(
            clinic=self.clinic,
            owner=self.owner,
            source_id="p-race",
            name="Musti",
            species="dog",
            date_of_birth=None,
            source_updated_at=datetime.fromtimestamp(
                1736500000,
                timezone.utc,
            ),
        )

        with patch(
            "imports.services._find_patient",
            side_effect=[None, existing],
        ) as mock_find:
            response = self.api_client.post(
                self.patients_url,
                {
                    "records": [
                        {
                            "source_id": "p-race",
                            "name": "Musti",
                            "species": "dog",
                            "owner_source_id": "c-1",
                            "source_updated_at": 1736500000,
                        }
                    ]
                },
                format="json",
            )

        self.assertEqual(
            mock_find.call_count,
            2,
        )
        result = response.json()["results"][0]
        self.assertEqual(
            result["status"],
            "already_existed",
        )
        self.assertEqual(
            result["id"],
            existing.id,
        )
