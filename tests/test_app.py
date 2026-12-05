"""Automated unit and integration tests for Cloud Attendance Tracker."""

from __future__ import annotations

import os
import tempfile
import unittest

from app import create_app
from db import compute_eligibility


class CloudAttendanceTestCase(unittest.TestCase):
    """Test suite covering web routes, DB persistence, CSV export, and JSON APIs."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_attendance.db")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.db_path,
                "SEED_DEMO": True,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_health_plain_and_json(self) -> None:
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_data(as_text=True), "OK")

        res_json = self.client.get("/health?format=json")
        self.assertEqual(res_json.status_code, 200)
        payload = res_json.get_json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["database"], "connected")

    def test_api_status_and_pages_render(self) -> None:
        for route in ("/", "/attendance", "/students", "/courses", "/reports", "/cloud"):
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Route {route} failed")

        status_res = self.client.get("/api/status")
        self.assertEqual(status_res.status_code, 200)
        data = status_res.get_json()
        self.assertEqual(data["status"], "healthy")
        self.assertGreaterEqual(data["counts"]["students"], 8)
        self.assertGreaterEqual(data["counts"]["courses"], 3)

    def test_add_edit_delete_student_flow(self) -> None:
        res = self.client.post(
            "/students/add",
            data={
                "roll_no": "DS-2199",
                "full_name": "Test Student",
                "email": "test@uni.edu",
                "semester": "DS 7th",
            },
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Added student Test Student (DS-2199).", res.get_data(as_text=True))

        # Duplicate roll number should be rejected gracefully
        dup = self.client.post(
            "/students/add",
            data={"roll_no": "ds-2199", "full_name": "Duplicate"},
            follow_redirects=True,
        )
        self.assertIn("already exists", dup.get_data(as_text=True))

        students_json = self.client.get("/api/students").get_json()["students"]
        created = next(s for s in students_json if s["roll_no"] == "DS-2199")

        detail = self.client.get(f"/students/{created['id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn("Test Student", detail.get_data(as_text=True))

        edit_res = self.client.post(
            f"/students/{created['id']}/edit",
            data={"full_name": "Updated Student", "email": "u@uni.edu", "semester": "DS 8th"},
            follow_redirects=True,
        )
        self.assertEqual(edit_res.status_code, 200)
        self.assertIn("Updated Student", edit_res.get_data(as_text=True))

        del_res = self.client.post(
            f"/students/{created['id']}/delete",
            follow_redirects=True,
        )
        self.assertEqual(del_res.status_code, 200)
        self.assertIn("Removed student Updated Student", del_res.get_data(as_text=True))

    def test_add_course_and_idempotent_attendance_upsert(self) -> None:
        course_res = self.client.post(
            "/courses/add",
            data={
                "code": "DS-499",
                "name": "Serverless Computing",
                "instructor": "Laraib Noor",
                "credits": "3",
            },
            follow_redirects=True,
        )
        self.assertEqual(course_res.status_code, 200)
        self.assertIn("DS-499", course_res.get_data(as_text=True))

        courses = self.client.get("/api/courses").get_json()["courses"]
        new_course = next(c for c in courses if c["code"] == "DS-499")
        students = self.client.get("/api/students").get_json()["students"]

        form_data = {"course_id": str(new_course["id"]), "attendance_date": "2026-12-05"}
        for s in students:
            form_data[f"status_{s['id']}"] = "Present"
            form_data[f"remarks_{s['id']}"] = "On time"

        first_save = self.client.post("/attendance", data=form_data, follow_redirects=True)
        self.assertEqual(first_save.status_code, 200)
        self.assertIn("Saved attendance for", first_save.get_data(as_text=True))

        # Update one student on same date/course -> must overwrite, not duplicate
        form_data[f"status_{students[0]['id']}"] = "Absent"
        second_save = self.client.post("/attendance", data=form_data, follow_redirects=True)
        self.assertEqual(second_save.status_code, 200)

        courses_after = self.client.get("/api/courses").get_json()["courses"]
        updated_course = next(c for c in courses_after if c["code"] == "DS-499")
        self.assertEqual(updated_course["session_count"], 1)
        self.assertEqual(updated_course["absent"], 1)
        self.assertEqual(updated_course["present"], len(students) - 1)

    def test_csv_exports_and_formula_neutralization(self) -> None:
        self.client.post(
            "/api/students",
            json={"roll_no": "DS-2999", "full_name": "=CMD()", "email": "x@uni.edu"},
        )
        summary_csv = self.client.get("/export/csv?type=summary")
        self.assertEqual(summary_csv.status_code, 200)
        self.assertEqual(summary_csv.mimetype, "text/csv")
        body = summary_csv.get_data(as_text=True)
        self.assertIn("Roll No,Full Name", body)
        self.assertIn("'=CMD()", body)

        logs_csv = self.client.get("/export/csv?type=logs")
        self.assertEqual(logs_csv.status_code, 200)
        self.assertIn("Date,Course Code,Course Name", logs_csv.get_data(as_text=True))

    def test_api_validation_and_404_handling(self) -> None:
        bad_student = self.client.post("/api/students", json={"roll_no": ""})
        self.assertEqual(bad_student.status_code, 400)

        bad_att = self.client.post(
            "/api/attendance",
            json={"student_id": 1, "course_id": 1, "attendance_date": "bad-date", "status": "Present"},
        )
        self.assertEqual(bad_att.status_code, 400)

        not_found_api = self.client.get("/api/does-not-exist")
        self.assertEqual(not_found_api.status_code, 404)
        self.assertIn("error", not_found_api.get_json())

        not_found_web = self.client.get("/students/999999")
        self.assertEqual(not_found_web.status_code, 404)

    def test_eligibility_calculations(self) -> None:
        self.assertEqual(compute_eligibility(3, 1, 1, 2)["percentage"], 80.0)
        self.assertEqual(compute_eligibility(3, 1, 1, 2)["label"], "Eligible")
        self.assertEqual(compute_eligibility(7, 0, 3, 0)["label"], "Warning")
        self.assertEqual(compute_eligibility(1, 0, 3, 0)["label"], "Shortage")
        self.assertIsNone(compute_eligibility(0, 0, 0, 0)["percentage"])

    def test_vercel_environment_detection(self) -> None:
        old_vercel = os.environ.get("VERCEL")
        try:
            os.environ["VERCEL"] = "1"
            vercel_app = create_app(
                {"TESTING": True, "DATABASE": self.db_path, "SEED_DEMO": True}
            )
            res = vercel_app.test_client().get("/api/status")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.get_json()["environment"]["platform"], "Vercel Serverless")
        finally:
            if old_vercel is None:
                os.environ.pop("VERCEL", None)
            else:
                os.environ["VERCEL"] = old_vercel


if __name__ == "__main__":
    unittest.main()
