import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from activity_1 import main


SEED_ROWS = [
    {
        "enrollment_id": "101",
        "student_name": "Arun",
        "email": "arun@example.com",
        "course": "Python",
        "fee_paid": "12000",
        "status": "Active",
    },
    {
        "enrollment_id": "102",
        "student_name": "Meena",
        "email": "meena@example.com",
        "course": "Playwright",
        "fee_paid": "15000",
        "status": "Active",
    },
    {
        "enrollment_id": "103",
        "student_name": "Ravi",
        "email": "ravi@example.com",
        "course": "FastAPI",
        "fee_paid": "10000",
        "status": "Completed",
    },
]


class EnrollmentApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.csv_path = Path(self.temp_dir.name) / "enrollments.csv"

        self.csv_path_patch = patch.object(main, "CSV_PATH", self.csv_path)
        self.csv_path_patch.start()
        self.addCleanup(self.csv_path_patch.stop)

        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

        self.startup_header = self.csv_path.read_text(encoding="utf-8").splitlines()[0]
        main.write_rows(SEED_ROWS)

    def test_lists_all_enrollments(self) -> None:
        response = self.client.get("/enrollments")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["enrollment_id"] for row in response.json()], [101, 102, 103])

    def test_filters_active_fastapi_enrollments(self) -> None:
        created = self.client.post(
            "/enrollments",
            json={
                "student_name": "Divya",
                "email": "divya@example.com",
                "course": "FastAPI",
                "fee_paid": 5000,
            },
        )
        self.assertEqual(created.status_code, 201)

        response = self.client.get(
            "/enrollments", params={"course": "FastAPI", "status": "Active"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [row["enrollment_id"] for row in response.json()],
            [created.json()["enrollment_id"]],
        )

    def test_creates_valid_enrollment(self) -> None:
        response = self.client.post(
            "/enrollments",
            json={
                "student_name": "Divya",
                "email": "divya@example.com",
                "course": "FastAPI",
                "fee_paid": 5000,
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json(),
            {
                "enrollment_id": 104,
                "student_name": "Divya",
                "email": "divya@example.com",
                "course": "FastAPI",
                "fee_paid": 5000,
                "status": "Active",
            },
        )

    def test_rejects_duplicate_email_case_insensitively(self) -> None:
        response = self.client.post(
            "/enrollments",
            json={
                "student_name": "Another Arun",
                "email": "ARUN@example.com",
                "course": "Python",
                "fee_paid": 1000,
            },
        )

        self.assertEqual(response.status_code, 409)

    def test_rejects_fee_above_course_total_without_writing(self) -> None:
        before = self.csv_path.read_text(encoding="utf-8")

        response = self.client.post(
            "/enrollments",
            json={
                "student_name": "Over Fee",
                "email": "over@example.com",
                "course": "FastAPI",
                "fee_paid": 10001,
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.csv_path.read_text(encoding="utf-8"), before)

    def test_rejects_completed_status_before_full_payment(self) -> None:
        before = self.client.get("/enrollments/101").json()

        response = self.client.put(
            "/enrollments/101",
            json={
                "student_name": "Arun",
                "email": "arun@example.com",
                "course": "Python",
                "fee_paid": 11999,
                "status": "Completed",
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get("/enrollments/101").json(), before)

    def test_put_replaces_all_editable_fields(self) -> None:
        response = self.client.put(
            "/enrollments/101",
            json={
                "student_name": "Arun Kumar",
                "email": "arun.kumar@example.com",
                "course": "FastAPI",
                "fee_paid": 10000,
                "status": "Completed",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "enrollment_id": 101,
                "student_name": "Arun Kumar",
                "email": "arun.kumar@example.com",
                "course": "FastAPI",
                "fee_paid": 10000,
                "status": "Completed",
            },
        )

    def test_patch_changes_only_fee_paid(self) -> None:
        original = self.client.get("/enrollments/101").json()

        response = self.client.patch("/enrollments/101", json={"fee_paid": 6000})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["fee_paid"], 6000)
        for field in ("enrollment_id", "student_name", "email", "course", "status"):
            self.assertEqual(response.json()[field], original[field])

    def test_rejects_reactivating_cancelled_enrollment(self) -> None:
        cancelled = self.client.patch(
            "/enrollments/103", json={"status": "Cancelled"}
        )
        self.assertEqual(cancelled.status_code, 200)

        response = self.client.patch("/enrollments/103", json={"status": "Active"})

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            self.client.get("/enrollments/103").json()["status"], "Cancelled"
        )

    def test_deletes_enrollment_and_returns_404_afterward(self) -> None:
        response = self.client.delete("/enrollments/101")

        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.client.get("/enrollments/101").status_code, 404)

    def test_startup_creates_csv_with_exact_header(self) -> None:
        self.assertEqual(
            self.startup_header,
            "enrollment_id,student_name,email,course,fee_paid,status",
        )


if __name__ == "__main__":
    unittest.main()
