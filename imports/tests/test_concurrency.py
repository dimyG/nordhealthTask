"""Multi-threaded concurrency tests proving safe parallel retries and timestamp convergence."""

from datetime import datetime, timezone
import threading

from django.db import connections
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from imports.models import Client, Clinic, Patient


class ConcurrencyImportTests(TransactionTestCase):
    """Exercise real file-backed SQLite WAL concurrency across parallel worker threads.

    :return: None.
    :raises AssertionError: If duplicates, lock errors, ID mismatches, or stale overwrites occur.
    """

    def setUp(self):
        """Create a test clinic and close idle handles before threads connect.

        :return: None.
        :raises None: Standard TransactionTestCase setup.
        """
        self.clinic = Clinic.objects.create(name="Kettu Vet Concurrent")
        self.clients_url = f"/api/clinics/{self.clinic.id}/clients/bulk"
        self.patients_url = f"/api/clinics/{self.clinic.id}/patients/bulk"
        connections.close_all()

    def _run_concurrent_requests(
        self,
        url,
        payloads,
    ):
        """Fire multiple POST requests simultaneously via threading.Barrier (starting-gate sync).

        :param url: Target bulk endpoint URL string.
        :param payloads: List of JSON request body dicts, one per worker thread.
        :return: List of (status_code, response_json) tuples in arbitrary thread completion order.
        :raises RuntimeError: If any worker thread raises an unhandled exception.
        """
        # Synchronize all worker threads at a barrier so they hit the endpoint together.
        barrier = threading.Barrier(len(payloads))
        responses = []
        errors = []
        lock = threading.Lock()

        def worker(payload):
            """Execute one worker HTTP POST against the test database and close its DB handle.

            :param payload: JSON batch payload dictionary for this worker thread.
            :return: None.
            :raises None: Captures any exception into the shared errors list.
            """
            # Each thread creates its own APIClient and closes Django DB connections on exit.
            client = APIClient()
            try:
                barrier.wait(timeout=10)
                response = client.post(
                    url,
                    payload,
                    format="json",
                )
                with lock:
                    responses.append(
                        (
                            response.status_code,
                            response.json(),
                        )
                    )
            except Exception as exc:
                with lock:
                    errors.append(exc)
            finally:
                connections.close_all()

        # Start all worker threads and wait for completion.
        threads = [
            threading.Thread(
                target=worker,
                args=(payload,),
            )
            for payload in payloads
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        # Re-raise any unexpected worker failure immediately.
        if errors:
            raise RuntimeError(f"Concurrent worker raised exception: {errors[0]!r}")
        return responses

    def test_concurrent_identical_client_batches_create_once_with_same_ids(self):
        """Ensure 8 parallel identical client batches create 1 row each and return identical IDs.

        :return: None.
        :raises AssertionError: If any worker fails, duplicates are stored, or IDs diverge.
        """
        batch = {
            "records": [
                {
                    "source_id": f"c-conc-{idx}",
                    "first_name": "Anna",
                    "last_name": f"Owner-{idx}",
                    "email": f"owner{idx}@example.com",
                    "source_updated_at": 1736500000,
                }
                for idx in range(10)
            ]
        }
        payloads = [batch for _ in range(8)]

        responses = self._run_concurrent_requests(
            self.clients_url,
            payloads,
        )
        self.assertEqual(
            len(responses),
            8,
        )

        # Every worker must receive HTTP 200 with zero failed records.
        statuses_by_source = {f"c-conc-{idx}": [] for idx in range(10)}
        ids_by_source = {f"c-conc-{idx}": set() for idx in range(10)}
        for status_code, body in responses:
            self.assertEqual(
                status_code,
                200,
            )
            for item in body["results"]:
                statuses_by_source[item["source_id"]].append(item["status"])
                ids_by_source[item["source_id"]].add(item["id"])

        # Each client must be created exactly once and seen as already_existed 7 times.
        for source_id in statuses_by_source:
            statuses = statuses_by_source[source_id]
            self.assertEqual(
                statuses.count("created"),
                1,
            )
            self.assertEqual(
                statuses.count("already_existed"),
                7,
            )
            self.assertEqual(
                len(ids_by_source[source_id]),
                1,
            )

        self.assertEqual(
            Client.objects.filter(clinic=self.clinic).count(),
            10,
        )

    def test_concurrent_identical_patient_batches_create_once_with_same_ids(self):
        """Ensure 8 parallel identical patient batches create 1 row each and return identical IDs.

        :return: None.
        :raises AssertionError: If any worker fails, duplicates are stored, or IDs diverge.
        """
        # Seed 10 owners before running concurrent patient batches.
        APIClient().post(
            self.clients_url,
            {
                "records": [
                    {
                        "source_id": f"c-owner-{idx}",
                        "first_name": "Owner",
                        "last_name": f"N-{idx}",
                        "source_updated_at": 1736500000,
                    }
                    for idx in range(10)
                ]
            },
            format="json",
        )
        connections.close_all()

        batch = {
            "records": [
                {
                    "source_id": f"p-conc-{idx}",
                    "name": f"Pet-{idx}",
                    "species": "dog",
                    "date_of_birth": "2021-05-14",
                    "owner_source_id": f"c-owner-{idx}",
                    "source_updated_at": 1736500000,
                }
                for idx in range(10)
            ]
        }
        responses = self._run_concurrent_requests(
            self.patients_url,
            [batch for _ in range(8)],
        )

        # Verify each patient was created once, retried 7 times, and returned one unique ID.
        statuses_by_source = {f"p-conc-{idx}": [] for idx in range(10)}
        ids_by_source = {f"p-conc-{idx}": set() for idx in range(10)}
        for status_code, body in responses:
            self.assertEqual(
                status_code,
                200,
            )
            for item in body["results"]:
                statuses_by_source[item["source_id"]].append(item["status"])
                ids_by_source[item["source_id"]].add(item["id"])

        for source_id in statuses_by_source:
            statuses = statuses_by_source[source_id]
            self.assertEqual(
                statuses.count("created"),
                1,
            )
            self.assertEqual(
                statuses.count("already_existed"),
                7,
            )
            self.assertEqual(
                len(ids_by_source[source_id]),
                1,
            )

        self.assertEqual(
            Patient.objects.filter(clinic=self.clinic).count(),
            10,
        )

    def test_concurrent_mixed_timestamp_client_race_converges_to_newest(self):
        """Ensure racing client payloads with timestamps 100..500 always converge to t=500.

        :return: None.
        :raises AssertionError: If older threads overwrite newer data or duplicates appear.
        """
        payloads = [
            {
                "records": [
                    {
                        "source_id": "c-race-ts",
                        "first_name": "Anna",
                        "last_name": f"Name-{ts}",
                        "source_updated_at": ts,
                    }
                ]
            }
            for ts in (100, 200, 300, 400, 500)
        ]

        responses = self._run_concurrent_requests(
            self.clients_url,
            payloads,
        )
        returned_ids = set()
        created_count = 0
        for status_code, body in responses:
            self.assertEqual(
                status_code,
                200,
            )
            item = body["results"][0]
            returned_ids.add(item["id"])
            if item["status"] == "created":
                created_count += 1
            elif item["status"] == "failed":
                self.assertEqual(
                    item["error"]["code"],
                    "stale_update",
                )
            else:
                self.assertEqual(
                    item["status"],
                    "updated",
                )

        # Regardless of thread execution order, exactly 1 row exists and holds t=500.
        self.assertEqual(
            created_count,
            1,
        )
        self.assertEqual(
            len(returned_ids),
            1,
        )
        self.assertEqual(
            Client.objects.filter(
                clinic=self.clinic,
                source_id="c-race-ts",
            ).count(),
            1,
        )
        stored = Client.objects.get(
            clinic=self.clinic,
            source_id="c-race-ts",
        )
        self.assertEqual(
            stored.last_name,
            "Name-500",
        )
        self.assertEqual(
            stored.source_updated_at,
            datetime.fromtimestamp(
                500,
                timezone.utc,
            ),
        )

    def test_concurrent_mixed_timestamp_patient_race_converges_to_newest(self):
        """Ensure racing patient payloads with timestamps 100..500 always converge to t=500.

        :return: None.
        :raises AssertionError: If older threads overwrite newer data or duplicates appear.
        """
        APIClient().post(
            self.clients_url,
            {
                "records": [
                    {
                        "source_id": "c-race-owner",
                        "first_name": "Anna",
                        "last_name": "Korhonen",
                        "source_updated_at": 100,
                    }
                ]
            },
            format="json",
        )
        connections.close_all()

        payloads = [
            {
                "records": [
                    {
                        "source_id": "p-race-ts",
                        "name": f"Musti-{ts}",
                        "species": "dog",
                        "owner_source_id": "c-race-owner",
                        "source_updated_at": ts,
                    }
                ]
            }
            for ts in (100, 200, 300, 400, 500)
        ]

        responses = self._run_concurrent_requests(
            self.patients_url,
            payloads,
        )
        returned_ids = set()
        created_count = 0
        for status_code, body in responses:
            self.assertEqual(
                status_code,
                200,
            )
            item = body["results"][0]
            returned_ids.add(item["id"])
            if item["status"] == "created":
                created_count += 1
            elif item["status"] == "failed":
                self.assertEqual(
                    item["error"]["code"],
                    "stale_update",
                )
            else:
                self.assertEqual(
                    item["status"],
                    "updated",
                )

        self.assertEqual(
            created_count,
            1,
        )
        self.assertEqual(
            len(returned_ids),
            1,
        )
        self.assertEqual(
            Patient.objects.filter(
                clinic=self.clinic,
                source_id="p-race-ts",
            ).count(),
            1,
        )
        stored = Patient.objects.get(
            clinic=self.clinic,
            source_id="p-race-ts",
        )
        self.assertEqual(
            stored.name,
            "Musti-500",
        )
        self.assertEqual(
            stored.source_updated_at,
            datetime.fromtimestamp(
                500,
                timezone.utc,
            ),
        )
