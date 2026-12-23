"""Tests for patient bulk import, owner dependency, and multi-clinic isolation."""

from datetime import date

from django.test import TestCase
from rest_framework.test import APIClient

from imports.models import Client, Clinic, Patient


class PatientBulkAndClinicIsolationTests(TestCase):
    """Verify patient owner resolution, partial batch success, and clinic isolation.

    :return: None.
    :raises AssertionError: If owner dependency or multi-clinic isolation checks fail.
    """

    def setUp(self):
        """Create two isolated test clinics and seed an owner in each clinic.

        :return: None.
        :raises None: Standard test setup.
        """
        self.api_client = APIClient()
        self.clinic_a = Clinic.objects.create(name="Kettu Vet Helsinki")
        self.clinic_b = Clinic.objects.create(name="Kettu Vet Oulu")
        self.clinic_a_clients_url = f"/api/clinics/{self.clinic_a.id}/clients/bulk"
        self.clinic_a_patients_url = f"/api/clinics/{self.clinic_a.id}/patients/bulk"
        self.clinic_b_clients_url = f"/api/clinics/{self.clinic_b.id}/clients/bulk"
        self.clinic_b_patients_url = f"/api/clinics/{self.clinic_b.id}/patients/bulk"

        # Seed two owners in Clinic A for patient tests.
        self.api_client.post(
            self.clinic_a_clients_url,
            {
                "records": [
                    {
                        "source_id": "c-1",
                        "first_name": "Anna",
                        "last_name": "Korhonen",
                        "source_updated_at": 1736500000,
                    },
                    {
                        "source_id": "c-2",
                        "first_name": "Mikko",
                        "last_name": "Virtanen",
                        "source_updated_at": 1736500000,
                    },
                ]
            },
            format="json",
        )

    def test_patient_batch_with_missing_owner_fails_only_that_patient(self):
        """Ensure a missing owner fails only that patient while sibling patients succeed.

        :return: None.
        :raises AssertionError: If valid patients fail or missing-owner error differs.
        """
        response = self.api_client.post(
            self.clinic_a_patients_url,
            {
                "records": [
                    {
                        "source_id": "p-1",
                        "name": "Musti",
                        "species": "dog",
                        "date_of_birth": "2021-05-14",
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    },
                    {
                        "source_id": "p-missing-owner",
                        "name": "Orphan",
                        "species": "cat",
                        "owner_source_id": "no-such-owner",
                        "source_updated_at": 1736500000,
                    },
                    {
                        "source_id": "p-2",
                        "name": "Misu",
                        "species": "cat",
                        "owner_source_id": "c-2",
                        "source_updated_at": 1736500000,
                    },
                ]
            },
            format="json",
        )
        self.assertEqual(
            response.status_code,
            200,
        )
        body = response.json()
        self.assertEqual(
            body["summary"],
            {
                "total": 3,
                "created": 2,
                "updated": 0,
                "already_existed": 0,
                "failed": 1,
            },
        )
        results = body["results"]
        self.assertEqual(
            results[0]["status"],
            "created",
        )
        self.assertEqual(
            results[1]["status"],
            "failed",
        )
        self.assertIsNone(results[1]["id"])
        self.assertEqual(
            results[1]["error"]["code"],
            "owner_not_found",
        )
        self.assertEqual(
            results[2]["status"],
            "created",
        )
        self.assertEqual(
            Patient.objects.count(),
            2,
        )

    def test_patient_cannot_reference_owner_in_another_clinic(self):
        """Ensure Clinic B cannot link a patient to Clinic A's owner source_id.

        :return: None.
        :raises AssertionError: If cross-clinic owner lookup succeeds.
        """
        # Clinic A has c-1, but Clinic B has no clients yet.
        response = self.api_client.post(
            self.clinic_b_patients_url,
            {
                "records": [
                    {
                        "source_id": "p-cross",
                        "name": "Rex",
                        "species": "dog",
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            response.status_code,
            200,
        )
        result = response.json()["results"][0]
        self.assertEqual(
            result["status"],
            "failed",
        )
        self.assertEqual(
            result["error"]["code"],
            "owner_not_found",
        )
        self.assertEqual(
            Patient.objects.count(),
            0,
        )

    def test_multi_clinic_isolation_allows_same_source_ids_for_clients_and_patients(self):
        """Ensure two clinics can share identical legacy source_ids without colliding.

        :return: None.
        :raises AssertionError: If IDs collide or patients link to the wrong clinic's owner.
        """
        # Create c-1 in Clinic B as well (Clinic A already has c-1 from setUp).
        res_client_b = self.api_client.post(
            self.clinic_b_clients_url,
            {
                "records": [
                    {
                        "source_id": "c-1",
                        "first_name": "Pekka",
                        "last_name": "Koskinen",
                        "source_updated_at": 1736500000,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            res_client_b.json()["results"][0]["status"],
            "created",
        )

        # Create p-1 in both clinics referencing each clinic's own c-1.
        res_pat_a = self.api_client.post(
            self.clinic_a_patients_url,
            {
                "records": [
                    {
                        "source_id": "p-1",
                        "name": "Musti",
                        "species": "dog",
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    }
                ]
            },
            format="json",
        )
        res_pat_b = self.api_client.post(
            self.clinic_b_patients_url,
            {
                "records": [
                    {
                        "source_id": "p-1",
                        "name": "Luna",
                        "species": "cat",
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    }
                ]
            },
            format="json",
        )

        pat_a_id = res_pat_a.json()["results"][0]["id"]
        pat_b_id = res_pat_b.json()["results"][0]["id"]
        self.assertNotEqual(
            pat_a_id,
            pat_b_id,
        )
        self.assertEqual(
            Client.objects.count(),
            3,
        )
        self.assertEqual(
            Patient.objects.count(),
            2,
        )

        # Verify each patient points strictly to its own clinic's client.
        pat_a = Patient.objects.get(id=pat_a_id)
        pat_b = Patient.objects.get(id=pat_b_id)
        self.assertEqual(
            pat_a.owner.clinic_id,
            self.clinic_a.id,
        )
        self.assertEqual(
            pat_b.owner.clinic_id,
            self.clinic_b.id,
        )

    def test_patient_date_of_birth_validation_and_optional_handling(self):
        """Ensure valid YYYY-MM-DD, null, or omitted dates work while bad formats fail cleanly.

        :return: None.
        :raises AssertionError: If date parsing or partial batch failure fails.
        """
        response = self.api_client.post(
            self.clinic_a_patients_url,
            {
                "records": [
                    {
                        "source_id": "p-dob-valid",
                        "name": "Musti",
                        "species": "dog",
                        "date_of_birth": "2021-05-14",
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    },
                    {
                        "source_id": "p-dob-omitted",
                        "name": "Misu",
                        "species": "cat",
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    },
                    {
                        "source_id": "p-dob-null",
                        "name": "Piki",
                        "species": "dog",
                        "date_of_birth": None,
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    },
                    {
                        "source_id": "p-dob-dmy",
                        "name": "Bad1",
                        "species": "dog",
                        "date_of_birth": "14-05-2021",
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    },
                    {
                        "source_id": "p-dob-compact",
                        "name": "Bad2",
                        "species": "dog",
                        "date_of_birth": "20210514",
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    },
                    {
                        "source_id": "p-dob-text",
                        "name": "Bad3",
                        "species": "dog",
                        "date_of_birth": "not-a-date",
                        "owner_source_id": "c-1",
                        "source_updated_at": 1736500000,
                    },
                ]
            },
            format="json",
        )
        body = response.json()
        self.assertEqual(
            body["summary"],
            {
                "total": 6,
                "created": 3,
                "updated": 0,
                "already_existed": 0,
                "failed": 3,
            },
        )
        self.assertEqual(
            Patient.objects.get(
                clinic=self.clinic_a,
                source_id="p-dob-valid",
            ).date_of_birth,
            date(
                2021,
                5,
                14,
            ),
        )
        for idx in (3, 4, 5):
            self.assertEqual(
                body["results"][idx]["error"]["code"],
                "validation_error",
            )

    def test_patient_owner_transfer_valid_and_missing_new_owner(self):
        """Ensure valid owner transfers update while missing new owners fail safely without mutation.

        :return: None.
        :raises AssertionError: If valid transfer fails or invalid transfer mutates existing owner.
        """
        res1 = self.api_client.post(
            self.clinic_a_patients_url,
            {
                "records": [
                    {
                        "source_id": "p-xfer",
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

        # Transfer ownership from c-1 to c-2 with newer timestamp.
        res2 = self.api_client.post(
            self.clinic_a_patients_url,
            {
                "records": [
                    {
                        "source_id": "p-xfer",
                        "name": "Musti",
                        "species": "dog",
                        "owner_source_id": "c-2",
                        "source_updated_at": 200,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(
            res2.json()["results"][0]["status"],
            "updated",
        )
        self.assertEqual(
            res2.json()["results"][0]["id"],
            patient_id,
        )
        self.assertEqual(
            Patient.objects.get(id=patient_id).owner.source_id,
            "c-2",
        )

        # Attempting transfer to a nonexistent owner must fail without altering current owner c-2.
        res3 = self.api_client.post(
            self.clinic_a_patients_url,
            {
                "records": [
                    {
                        "source_id": "p-xfer",
                        "name": "Musti",
                        "species": "dog",
                        "owner_source_id": "c-missing",
                        "source_updated_at": 300,
                    }
                ]
            },
            format="json",
        )
        res3_item = res3.json()["results"][0]
        self.assertEqual(
            res3_item["status"],
            "failed",
        )
        self.assertIsNone(res3_item["id"])
        self.assertEqual(
            res3_item["error"]["code"],
            "owner_not_found",
        )
        self.assertEqual(
            Patient.objects.get(id=patient_id).owner.source_id,
            "c-2",
        )

    def test_bulk_patients_envelope_and_clinic_not_found(self):
        """Ensure bad envelopes return 400, unknown clinics return 404, and empty batches return 200.

        :return: None.
        :raises AssertionError: If envelope or clinic lookup HTTP statuses are wrong.
        """
        bad_res = self.api_client.post(
            self.clinic_a_patients_url,
            {},
            format="json",
        )
        missing_clinic_res = self.api_client.post(
            "/api/clinics/99999/patients/bulk",
            {"records": []},
            format="json",
        )
        empty_res = self.api_client.post(
            self.clinic_a_patients_url,
            {"records": []},
            format="json",
        )
        self.assertEqual(
            bad_res.status_code,
            400,
        )
        self.assertEqual(
            missing_clinic_res.status_code,
            404,
        )
        self.assertEqual(
            empty_res.status_code,
            200,
        )
        self.assertEqual(
            empty_res.json()["summary"]["total"],
            0,
        )
