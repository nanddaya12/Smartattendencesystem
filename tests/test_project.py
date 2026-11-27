import io
import os
import subprocess
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
from werkzeug.security import check_password_hash

import app
import db_utils
import recognition
import train


class LocalAttendanceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_dir.name, "attendance.db")
        self.sqlite_path_patches = [
            patch.object(db_utils, "SQLITE_PATH", self.database_path),
            patch.object(app, "SQLITE_PATH", self.database_path),
            patch("mysql.connector.connect", side_effect=OSError("isolated test database")),
        ]
        for path_patch in self.sqlite_path_patches:
            path_patch.start()
        db_utils._ACTIVE_DB_TYPE = None
        db_utils._MYSQL_FALLBACK_REPORTED = True
        db_utils.init_sqlite_db()
        self.client = app.app.test_client()
        self.original_testing = app.app.config["TESTING"]
        app.app.config["TESTING"] = True

        conn = db_utils.get_db_connection()
        cursor = conn.cursor()
        cursor.executemany(
            """
            INSERT INTO employees (name, section, roll_no, cnic)
            VALUES (%s, %s, %s, %s)
            """,
            [
                ("Test Student One", 1, "TEST001", "1234567890123"),
                ("Test Student Two", 1, "TEST002", "1234567890124"),
            ],
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        app.app.config["TESTING"] = self.original_testing
        for path_patch in reversed(self.sqlite_path_patches):
            path_patch.stop()
        db_utils._ACTIVE_DB_TYPE = None
        db_utils._MYSQL_FALLBACK_REPORTED = False
        self.temp_dir.cleanup()

    def csrf_token(self):
        with self.client.session_transaction() as session:
            return session["_csrf_token"]

    def login_teacher(self):
        self.assertEqual(self.client.get("/teacher-access").status_code, 200)
        response = self.client.post(
            "/teacher-access",
            data={
                "_csrf_token": self.csrf_token(),
                "mode": "register",
                "full_name": "Test Teacher",
                "username": "test.teacher",
                "password": "example-password-123",
                "confirm_password": "example-password-123",
            },
        )
        self.assertEqual(response.status_code, 302)

    def test_teacher_auth_and_complete_attendance_workflow(self):
        self.login_teacher()

        teachers = sqlite3.connect(self.database_path)
        password_hash = teachers.execute(
            "SELECT password_hash FROM teachers WHERE username = ?",
            ("test.teacher",),
        ).fetchone()[0]
        teachers.close()
        self.assertTrue(check_password_hash(password_hash, "example-password-123"))

        dashboard = self.client.get("/?page=take-attendance")
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotIn(b"phone-camera", dashboard.data)
        claim_response = self.client.post(
            "/claim_subject",
            data={
                "_csrf_token": self.csrf_token(),
                "subject_name": "General",
                "attendance_date": app.local_today(),
            },
        )
        self.assertEqual(claim_response.status_code, 302)

        with patch.object(app, "face_model_ready", return_value=True):
            response = self.client.post(
                "/start_section_attendance",
                data={
                    "_csrf_token": self.csrf_token(),
                    "attendance_date": app.local_today(),
                    "subject": "General",
                    "section": "1",
                },
            )
        self.assertEqual(response.status_code, 302)
        self.assertIn("attendance_session_id=", response.location)

        session_response = self.client.get(response.location)
        self.assertEqual(session_response.status_code, 200)
        self.assertIn(b"Laptop webcam face scanner", session_response.data)

        conn = db_utils.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM employees WHERE roll_no = %s ORDER BY id", ("TEST001",))
        present_student_id = cursor.fetchone()[0]
        cursor.execute("SELECT id FROM attendance_sessions WHERE status = 'OPEN'")
        session_id = cursor.fetchone()[0]
        conn.close()

        self.assertTrue(db_utils.record_attendance_once(present_student_id, section=1, session_id=session_id))
        self.assertFalse(db_utils.record_attendance_once(present_student_id, section=1, session_id=session_id))

        finish_response = self.client.post(
            "/finish_section_attendance",
            data={"_csrf_token": self.csrf_token(), "session_id": str(session_id)},
        )
        self.assertEqual(finish_response.status_code, 302)
        conn = db_utils.get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT status, COUNT(*) FROM attendance WHERE session_id = %s GROUP BY status",
            (session_id,),
        )
        self.assertEqual(dict(cursor.fetchall()), {"ABSENT": 1, "IN": 1})
        conn.close()

        retake_response = self.client.post(
            "/retake_section_attendance",
            data={"_csrf_token": self.csrf_token(), "session_id": str(session_id)},
        )
        self.assertEqual(retake_response.status_code, 302)
        conn = db_utils.get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT status FROM attendance_sessions WHERE id = %s",
            (session_id,),
        )
        self.assertEqual(cursor.fetchone()[0], "OPEN")
        cursor.execute("SELECT COUNT(*) FROM attendance WHERE session_id = %s AND status = 'RETAKEN_ABSENT'", (session_id,))
        self.assertEqual(cursor.fetchone()[0], 1)
        cursor.execute(
            "SELECT DISTINCT DATE(timestamp) FROM attendance WHERE session_id = %s",
            (session_id,),
        )
        self.assertEqual(cursor.fetchone()[0], app.local_today())
        conn.close()

        with patch.object(app, "face_model_ready", return_value=True):
            second_retake_response = self.client.post(
                "/finish_section_attendance",
                data={"_csrf_token": self.csrf_token(), "session_id": str(session_id)},
            )
        self.assertEqual(second_retake_response.status_code, 302)
        conn = db_utils.get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT status, COUNT(*) FROM attendance WHERE session_id = %s GROUP BY status",
            (session_id,),
        )
        self.assertEqual(
            dict(cursor.fetchall()),
            {"ABSENT": 1, "IN": 1, "RETAKEN_ABSENT": 1},
        )
        conn.close()
        attendance_history = self.client.get(
            f"/?page=view-attendance&attendance_date={app.local_today()}&subject=General"
        )
        self.assertEqual(attendance_history.status_code, 200)
        self.assertIn(b"Previously absent (retaken)", attendance_history.data)
        exported_history = self.client.get("/export_csv")
        self.assertEqual(exported_history.status_code, 200)
        self.assertIn(b"Previously absent (retaken)", exported_history.data)
        self.assertIn(app.local_today().encode(), exported_history.data)

    def test_only_subject_owner_can_start_finish_or_retake_attendance(self):
        self.login_teacher()
        self.assertEqual(self.client.get("/?page=take-attendance").status_code, 200)
        subject_response = self.client.post(
            "/add_subject",
            data={
                "_csrf_token": self.csrf_token(),
                "subject_name": "Mathematics",
                "attendance_date": app.local_today(),
            },
        )
        self.assertEqual(subject_response.status_code, 302)

        conn = sqlite3.connect(self.database_path)
        owner_id = conn.execute(
            "SELECT created_by FROM subjects WHERE name = ?",
            ("Mathematics",),
        ).fetchone()[0]
        conn.close()
        with self.client.session_transaction() as session:
            self.assertEqual(session["teacher_id"], owner_id)

        other_teacher = app.app.test_client()
        self.assertEqual(other_teacher.get("/teacher-access").status_code, 200)
        other_token = other_teacher.session_transaction()
        csrf_token = other_token.__enter__()["_csrf_token"]
        other_token.__exit__(None, None, None)
        login_response = other_teacher.post(
            "/teacher-access",
            data={
                "_csrf_token": csrf_token,
                "mode": "register",
                "full_name": "Other Test Teacher",
                "username": "other.teacher",
                "password": "example-password-456",
                "confirm_password": "example-password-456",
            },
        )
        self.assertEqual(login_response.status_code, 302)

        other_dashboard = other_teacher.get("/?page=take-attendance")
        self.assertEqual(other_dashboard.status_code, 200)
        self.assertNotIn(b'<option value="Mathematics"', other_dashboard.data)
        with other_teacher.session_transaction() as session:
            other_csrf = session["_csrf_token"]

        with patch.object(app, "face_model_ready", return_value=True):
            denied_start = other_teacher.post(
                "/start_section_attendance",
                data={
                    "_csrf_token": other_csrf,
                    "attendance_date": app.local_today(),
                    "subject": "Mathematics",
                    "section": "1",
                },
            )
        self.assertEqual(denied_start.status_code, 302)
        conn = sqlite3.connect(self.database_path)
        self.assertEqual(
            conn.execute(
                "SELECT COUNT(*) FROM attendance_sessions WHERE subject = ?",
                ("Mathematics",),
            ).fetchone()[0],
            0,
        )
        conn.close()

        with self.client.session_transaction() as session:
            owner_csrf = session["_csrf_token"]
        with patch.object(app, "face_model_ready", return_value=True):
            owner_start = self.client.post(
                "/start_section_attendance",
                data={
                    "_csrf_token": owner_csrf,
                    "attendance_date": app.local_today(),
                    "subject": "Mathematics",
                    "section": "1",
                },
            )
        query = owner_start.location.split("?", 1)[1]
        session_id = int(query.split("attendance_session_id=", 1)[1].split("&", 1)[0])

        with patch.object(app, "face_model_ready", return_value=True):
            camera_response = other_teacher.get(f"/video_feed?session_id={session_id}")
        self.assertEqual(camera_response.status_code, 403)

        with other_teacher.session_transaction() as session:
            other_csrf = session["_csrf_token"]
        denied_finish = other_teacher.post(
            "/finish_section_attendance",
            data={"_csrf_token": other_csrf, "session_id": str(session_id)},
        )
        self.assertEqual(denied_finish.status_code, 302)
        conn = sqlite3.connect(self.database_path)
        self.assertEqual(
            conn.execute(
                "SELECT status FROM attendance_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()[0],
            "OPEN",
        )
        conn.close()

        with self.client.session_transaction() as session:
            owner_csrf = session["_csrf_token"]
        self.client.post(
            "/finish_section_attendance",
            data={"_csrf_token": owner_csrf, "session_id": str(session_id)},
        )
        with other_teacher.session_transaction() as session:
            other_csrf = session["_csrf_token"]
        denied_retake = other_teacher.post(
            "/retake_section_attendance",
            data={"_csrf_token": other_csrf, "session_id": str(session_id)},
        )
        self.assertEqual(denied_retake.status_code, 302)
        conn = sqlite3.connect(self.database_path)
        self.assertEqual(
            conn.execute(
                "SELECT status FROM attendance_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()[0],
            "COMPLETE",
        )
        conn.close()

    def test_write_routes_reject_missing_csrf_token(self):
        self.login_teacher()
        response = self.client.post("/add_subject", data={"subject_name": "Unauthorized"})
        self.assertEqual(response.status_code, 400)

    def test_student_enrollment_reports_saved_data_and_camera_failures_clearly(self):
        self.login_teacher()
        self.assertEqual(self.client.get("/?page=register-student").status_code, 200)
        registration_data = {
            "name": "New Test Student",
            "section": "2",
            "roll_no": "NEW001",
            "cnic": "1234567890999",
            "capture_method": "camera",
        }

        with patch.object(
            app.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                args=["recognition.py"],
                returncode=0,
                stdout="STUDENT_SAVED: yes\nFACE_MODEL_STATUS: warning: no usable face samples",
                stderr="",
            ),
        ) as run:
            saved = self.client.post(
                "/add_person",
                data={"_csrf_token": self.csrf_token(), **registration_data},
                follow_redirects=True,
            )
        self.assertIn(b"New Test Student", saved.data)
        self.assertIn(b"face photos were saved", saved.data)
        self.assertIn(b"The student is saved, but the face model needs attention", saved.data)
        self.assertTrue(run.call_args.kwargs["capture_output"])

        with patch.object(
            app.subprocess,
            "run",
            side_effect=subprocess.CalledProcessError(
                returncode=1,
                cmd=["recognition.py"],
                output="",
                stderr="❌ Error: Unable to access camera.",
            ),
        ):
            failed = self.client.post(
                "/add_person",
                data={
                    "_csrf_token": self.csrf_token(),
                    **registration_data,
                    "name": "Camera Test Student",
                    "roll_no": "NEW002",
                    "cnic": "1234567890998",
                },
                follow_redirects=True,
            )
        self.assertIn(b"Student was not saved: ", failed.data)
        self.assertIn(b"Unable to access camera.", failed.data)

    def test_student_login_shows_only_the_signed_in_students_history(self):
        conn = db_utils.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM employees WHERE roll_no = %s", ("TEST001",))
        student_id = cursor.fetchone()[0]
        conn.close()
        self.assertTrue(db_utils.record_attendance_once(student_id))

        self.assertEqual(self.client.get("/student-access").status_code, 200)
        response = self.client.post(
            "/student-access",
            data={
                "_csrf_token": self.csrf_token(),
                "roll_no": "TEST001",
                "cnic": "1234567890123",
            },
        )
        self.assertEqual(response.status_code, 302)
        dashboard = self.client.get("/student-dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Test Student One", dashboard.data)
        self.assertNotIn(b"Test Student Two", dashboard.data)
        self.assertNotIn(b"1234567890123", dashboard.data)

    def test_student_face_login_requires_repeated_match_and_keeps_logout_working(self):
        conn = db_utils.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM employees WHERE roll_no = %s", ("TEST001",))
        student_id = cursor.fetchone()[0]
        conn.close()

        cascade = MagicMock()
        cascade.empty.return_value = False
        cascade.detectMultiScale.return_value = np.array([[0, 0, 100, 100]])
        recognizer = MagicMock()
        recognizer.predict.side_effect = [(student_id, 30.0), (student_id, 35.0), (student_id, 32.0)]
        self.client.get("/student-access")
        with self.client.session_transaction() as session:
            csrf_token = session["_csrf_token"]

        with (
            patch.object(app, "face_model_ready", return_value=True),
            patch.object(app.cv2, "CascadeClassifier", return_value=cascade),
            patch.object(app.cv2.face, "LBPHFaceRecognizer_create", return_value=recognizer),
            patch.object(app.cv2, "imdecode", return_value=np.zeros((100, 100, 3), dtype=np.uint8)),
            patch.object(app.cv2, "cvtColor", return_value=np.zeros((100, 100), dtype=np.uint8)),
            patch.object(app.cv2, "resize", return_value=np.zeros((200, 200), dtype=np.uint8)),
        ):
            response = self.client.post(
                "/student-face-login",
                data={
                    "_csrf_token": csrf_token,
                    "frames": [
                        (io.BytesIO(b"frame one"), "frame-one.jpg"),
                        (io.BytesIO(b"frame two"), "frame-two.jpg"),
                        (io.BytesIO(b"frame three"), "frame-three.jpg"),
                    ],
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["redirect"], "/student-dashboard")
        dashboard = self.client.get(response.json["redirect"])
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Test Student One", dashboard.data)
        self.assertNotIn(b"Test Student Two", dashboard.data)
        with self.client.session_transaction() as session:
            logout_token = session["_csrf_token"]
        logout = self.client.post("/student-logout", data={"_csrf_token": logout_token})
        self.assertEqual(logout.status_code, 302)

    def test_student_face_login_rejects_single_frame_match_and_multiple_faces(self):
        conn = db_utils.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM employees WHERE roll_no = %s", ("TEST001",))
        student_id = cursor.fetchone()[0]
        conn.close()

        cascade = MagicMock()
        cascade.empty.return_value = False
        cascade.detectMultiScale.return_value = np.array([[0, 0, 100, 100]])
        recognizer = MagicMock()
        recognizer.predict.side_effect = [(student_id, 30.0), (student_id, 60.0), (student_id, 65.0)]
        self.client.get("/student-access")
        with self.client.session_transaction() as session:
            csrf_token = session["_csrf_token"]

        with (
            patch.object(app, "face_model_ready", return_value=True),
            patch.object(app.cv2, "CascadeClassifier", return_value=cascade),
            patch.object(app.cv2.face, "LBPHFaceRecognizer_create", return_value=recognizer),
            patch.object(app.cv2, "imdecode", return_value=np.zeros((100, 100, 3), dtype=np.uint8)),
            patch.object(app.cv2, "cvtColor", return_value=np.zeros((100, 100), dtype=np.uint8)),
            patch.object(app.cv2, "resize", return_value=np.zeros((200, 200), dtype=np.uint8)),
        ):
            response = self.client.post(
                "/student-face-login",
                data={
                    "_csrf_token": csrf_token,
                    "frames": [
                        (io.BytesIO(b"frame one"), "frame-one.jpg"),
                        (io.BytesIO(b"frame two"), "frame-two.jpg"),
                        (io.BytesIO(b"frame three"), "frame-three.jpg"),
                    ],
                },
                content_type="multipart/form-data",
            )

            self.assertEqual(response.status_code, 401)
            with self.client.session_transaction() as session:
                self.assertNotIn("student_id", session)

            cascade.detectMultiScale.return_value = np.array([[0, 0, 100, 100], [120, 0, 100, 100]])
            multiple_faces = self.client.post(
                "/student-face-login",
                data={
                    "_csrf_token": csrf_token,
                    "frames": [
                        (io.BytesIO(b"frame one"), "frame-one.jpg"),
                        (io.BytesIO(b"frame two"), "frame-two.jpg"),
                        (io.BytesIO(b"frame three"), "frame-three.jpg"),
                    ],
                },
                content_type="multipart/form-data",
            )
        self.assertEqual(multiple_faces.status_code, 400)


class ModelTrainingSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.photo_dir = os.path.join(self.temp_dir.name, "photos")
        os.makedirs(self.photo_dir)
        self.photo_path = os.path.join(self.photo_dir, "sample.jpg")
        if not cv2.imwrite(self.photo_path, np.full((200, 200), 127, dtype=np.uint8)):
            self.fail("Could not create the synthetic training image.")
        self.model_path = os.path.join(self.temp_dir.name, "trainer.yml")
        self.labels_path = os.path.join(self.temp_dir.name, "labels.txt")
        self.original_paths = [
            patch.object(train, "TRAINER_PATH", self.model_path),
            patch.object(train, "LABELS_MAP_PATH", self.labels_path),
        ]
        for path_patch in self.original_paths:
            path_patch.start()

        conn = sqlite3.connect(os.path.join(self.temp_dir.name, "training.db"))
        conn.execute(
            "CREATE TABLE employees (id INTEGER PRIMARY KEY, name TEXT, photo_path TEXT)"
        )
        conn.execute(
            "CREATE TABLE faces (id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id INTEGER, encoding TEXT)"
        )
        conn.execute(
            "INSERT INTO employees (id, name, photo_path) VALUES (1, 'Synthetic Test Student', ?)",
            (self.photo_dir,),
        )
        conn.execute("INSERT INTO faces (employee_id, encoding) VALUES (99, 'previous sample')")
        conn.commit()
        conn.close()

        self.db_path = os.path.join(self.temp_dir.name, "training.db")
        self.connection_patch = patch.object(
            train,
            "get_db_connection",
            side_effect=lambda: db_utils.SQLiteConnectionWrapper(
                sqlite3.connect(self.db_path, timeout=10)
            ),
        )
        self.connection_patch.start()
        self.original_cascade_path = train.HAAR_SAFE_PATH
        if not os.path.isfile(self.original_cascade_path):
            raise FileNotFoundError(self.original_cascade_path)

    def tearDown(self):
        self.connection_patch.stop()
        for path_patch in reversed(self.original_paths):
            path_patch.stop()
        self.temp_dir.cleanup()

    def test_training_failure_preserves_previous_model_and_face_rows(self):
        with open(self.model_path, "wb") as model_file:
            model_file.write(b"known-good-model")
        class FailingRecognizer:
            def train(self, faces, labels):
                raise RuntimeError("synthetic training failure")

        def failing_factory():
            return FailingRecognizer()

        with patch.object(cv2.face, "LBPHFaceRecognizer_create", failing_factory):
            with self.assertRaisesRegex(RuntimeError, "synthetic training failure"):
                train.train_model()

        with open(self.model_path, "rb") as model_file:
            self.assertEqual(model_file.read(), b"known-good-model")
        conn = sqlite3.connect(self.db_path)
        self.assertEqual(conn.execute("SELECT employee_id FROM faces").fetchall(), [(99,)])
        conn.close()
        self.assertEqual(
            [
                name for name in os.listdir(self.temp_dir.name)
                if name.startswith(".trainer_")
            ],
            [],
        )
    def test_successful_training_atomically_writes_a_readable_model(self):
        success, message = train.train_model()

        self.assertTrue(success, message)
        self.assertTrue(os.path.isfile(self.model_path))
        recognizer = cv2.face.LBPHFaceRecognizer_create()
        recognizer.read(self.model_path)
        conn = sqlite3.connect(self.db_path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM faces").fetchone()[0], 2)
        conn.close()

    def test_no_valid_samples_preserves_the_current_model(self):
        with open(self.model_path, "wb") as model_file:
            model_file.write(b"known-good-model")
        os.remove(self.photo_path)

        success, message = train.train_model()

        self.assertFalse(success)
        self.assertIn("No face images", message)
        with open(self.model_path, "rb") as model_file:
            self.assertEqual(model_file.read(), b"known-good-model")
        conn = sqlite3.connect(self.db_path)
        self.assertEqual(conn.execute("SELECT employee_id FROM faces").fetchall(), [(99,)])
        conn.close()


class SQLiteSubjectMigrationTests(unittest.TestCase):
    def test_existing_subject_table_gains_nullable_owner_without_losing_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            database_path = os.path.join(directory, "legacy.db")
            conn = sqlite3.connect(database_path)
            conn.execute("""
                CREATE TABLE subjects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("INSERT INTO subjects (name) VALUES ('Legacy Subject')")
            conn.commit()
            conn.close()

            with patch.object(db_utils, "SQLITE_PATH", database_path):
                db_utils.init_sqlite_db()

            conn = sqlite3.connect(database_path)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(subjects)")}
            self.assertIn("created_by", columns)
            self.assertEqual(
                conn.execute(
                    "SELECT name, created_by FROM subjects WHERE name = ?",
                    ("Legacy Subject",),
                ).fetchone(),
                ("Legacy Subject", None),
            )
            conn.close()


class StudentEnrollmentResultTests(unittest.TestCase):
    def test_model_training_failure_does_not_report_saved_student_as_lost(self):
        with (
            patch.object(recognition, "save_to_mysql_realtime", return_value=True),
            patch.object(recognition, "write_to_excel"),
            patch.object(recognition, "train_model", return_value=(False, "No valid face samples.")),
        ):
            self.assertTrue(
                recognition.finish_enrollment(
                    "Saved Student",
                    r"E:\SmartAttendanceSystem\data\faces_temp\Saved Student",
                    [r"E:\SmartAttendanceSystem\data\faces_temp\Saved Student\face.jpg"],
                    2,
                    "SAVED001",
                    "1234567890001",
                )
            )


if __name__ == "__main__":
    unittest.main()
