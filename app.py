import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
import os
import io
import csv
import hmac
import json
import re
import secrets
import sqlite3
import subprocess
import threading
import tempfile
import webbrowser
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, flash, Response, jsonify, send_file
from flask import abort, session, url_for
import numpy as np
import cv2
from common_paths import APP_FOLDER, APP_PORT, EXCEL_PATH, TRAINER_PATH, HAAR_SAFE_PATH, is_safe_person_name
from db_utils import SQLITE_PATH, get_db_connection, is_person_in_db, get_db_status, record_attendance_once
from train import train_model
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
APP_DIR = os.path.dirname(os.path.abspath(__file__))
SECTIONS = (1, 2, 3)

def local_today():
    return datetime.now().date().isoformat()

def parse_attendance_date(value):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value or ""):
        return None
    try:
        selected_date = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None
    if selected_date > datetime.now().date():
        return None
    return selected_date.isoformat()

def get_subject_names(cursor, teacher_id):
    cursor.execute(
        "SELECT name FROM subjects WHERE created_by = %s ORDER BY name ASC",
        (teacher_id,)
    )
    return [row[0] for row in cursor.fetchall()]

def subject_is_owned_by(cursor, subject_name, teacher_id):
    cursor.execute(
        "SELECT 1 FROM subjects WHERE name = %s AND created_by = %s",
        (subject_name, teacher_id)
    )
    return cursor.fetchone() is not None

def find_subject(subject_names, requested_name):
    return next((name for name in subject_names if name.casefold() == (requested_name or "").strip().casefold()), None)

def get_session_secret():
    configured_secret = os.environ.get("FLASK_SECRET_KEY")
    if configured_secret:
        return configured_secret

    secret_path = os.path.join(APP_DIR, "teacher_session.key")
    try:
        with open(secret_path, "x", encoding="utf-8") as secret_file:
            secret_file.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    with open(secret_path, "r", encoding="utf-8") as secret_file:
        return secret_file.read().strip()

app.secret_key = get_session_secret()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=16 * 1024 * 1024,
)

def face_model_ready():
    if not os.path.isfile(TRAINER_PATH) or not hasattr(cv2, "face"):
        return False
    try:
        cv2.face.LBPHFaceRecognizer_create().read(TRAINER_PATH)
        return True
    except Exception:
        app.logger.exception("The face recognition model is present but cannot be loaded")
        return False

def get_teacher_db():
    conn = sqlite3.connect(SQLITE_PATH, timeout=10)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS teachers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    return conn

@app.before_request
def protect_teacher_pages():
    token = session.setdefault("_csrf_token", secrets.token_urlsafe(32))
    if request.method == "POST":
        submitted_token = request.form.get("_csrf_token", "") or request.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(token, submitted_token):
            abort(400, description="The form expired. Refresh the page and try again.")

    public_endpoints = {
        "teacher_access",
        "student_access",
        "student_face_login",
        "student_dashboard",
        "student_logout",
        "static"
    }
    if request.endpoint not in public_endpoints and not session.get("teacher_id"):
        return redirect(url_for("teacher_access", next=request.full_path))

@app.context_processor
def provide_csrf_token():
    return {"csrf_token": lambda: session.get("_csrf_token", "")}

def stage_gallery_uploads(uploaded_images):
    images = [image for image in uploaded_images if image.filename]
    if not images or len(images) > 5:
        return [], "Choose between 1 and 5 face photos from the gallery."

    staged_paths = []
    total_size = 0
    try:
        for image in images:
            extension = os.path.splitext(image.filename)[1].lower()
            if extension not in {".jpg", ".jpeg", ".png", ".webp"}:
                raise ValueError("Choose JPG, PNG, or WebP face photos.")
            image_bytes = image.read(8 * 1024 * 1024 + 1)
            total_size += len(image_bytes)
            if not image_bytes or len(image_bytes) > 8 * 1024 * 1024 or total_size > 16 * 1024 * 1024:
                raise ValueError("Each photo must be 8 MB or smaller, and all photos together must be 16 MB or smaller.")
            decoded_image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if decoded_image is None:
                raise ValueError("One of the selected files is not a supported image.")

            with tempfile.NamedTemporaryFile(
                mode="wb", suffix=".jpg", prefix="face_upload_", dir=APP_FOLDER, delete=False
            ) as temporary_image:
                temporary_path = temporary_image.name
            staged_paths.append(temporary_path)
            if not cv2.imwrite(temporary_path, decoded_image):
                raise ValueError("A selected photo could not be processed.")
    except (ValueError, OSError) as error:
        for temporary_path in staged_paths:
            try:
                os.remove(temporary_path)
            except OSError:
                app.logger.exception("Could not remove temporary gallery photo %s", temporary_path)
        return [], str(error)
    return staged_paths, None

@app.route("/teacher-access", methods=["GET", "POST"])
def teacher_access():
    if session.get("teacher_id"):
        return redirect(url_for("index"))

    if request.method == "POST":
        mode = request.form.get("mode", "login")
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")

        if mode == "register":
            full_name = request.form.get("full_name", "").strip()
            confirmation = request.form.get("confirm_password", "")
            if not full_name or len(full_name) > 100:
                flash("Enter your name (up to 100 characters).", "error")
            elif not re.fullmatch(r"[a-z0-9._-]{3,40}", username):
                flash("Username must be 3-40 characters: letters, numbers, dot, dash or underscore.", "error")
            elif len(password) < 8:
                flash("Password must be at least 8 characters.", "error")
            elif password != confirmation:
                flash("The passwords do not match.", "error")
            else:
                conn = get_teacher_db()
                try:
                    cursor = conn.execute(
                        "INSERT INTO teachers (full_name, username, password_hash) VALUES (?, ?, ?)",
                        (full_name, username, generate_password_hash(password))
                    )
                    conn.commit()
                    session.clear()
                    session["teacher_id"] = cursor.lastrowid
                    session["teacher_name"] = full_name
                    session.permanent = True
                    return redirect(url_for("index"))
                except sqlite3.IntegrityError:
                    flash("That username is already in use. Choose another one.", "error")
                finally:
                    conn.close()
        elif mode == "login":
            conn = get_teacher_db()
            try:
                row = conn.execute(
                    "SELECT id, full_name, password_hash FROM teachers WHERE username = ?",
                    (username,)
                ).fetchone()
            finally:
                conn.close()

            if row and check_password_hash(row[2], password):
                session.clear()
                session["teacher_id"] = row[0]
                session["teacher_name"] = row[1]
                session.permanent = True
                destination = request.args.get("next", "")
                if destination.startswith("/") and not destination.startswith("//") and "\\" not in destination:
                    return redirect(destination)
                return redirect(url_for("index"))
            flash("Username or password is incorrect.", "error")
        else:
            abort(400, description="Choose login or create account.")

    return render_template("teacher_access.html")

@app.route("/teacher-logout", methods=["POST"])
def teacher_logout():
    session.clear()
    flash("You have signed out.", "success")
    return redirect(url_for("teacher_access"))

@app.route("/student-access", methods=["GET", "POST"])
def student_access():
    if session.get("student_id"):
        return redirect(url_for("student_dashboard"))

    if request.method == "POST":
        roll_no = request.form.get("roll_no", "").strip().upper()
        cnic = re.sub(r"[-\s]", "", request.form.get("cnic", ""))
        if not re.fullmatch(r"[A-Z0-9/-]{1,30}", roll_no) or not re.fullmatch(r"\d{13}", cnic):
            flash("Roll number or CNIC is incorrect. Check your details or ask your teacher for help.", "error")
        else:
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, name FROM employees WHERE roll_no = %s AND cnic = %s",
                    (roll_no, cnic)
                )
                student = cursor.fetchone()
            finally:
                conn.close()

            if student:
                session.clear()
                session["_csrf_token"] = secrets.token_urlsafe(32)
                session["student_id"] = student[0]
                session["student_name"] = student[1]
                session.permanent = True
                return redirect(url_for("student_dashboard"))
            flash("Roll number or CNIC is incorrect. Check your details or ask your teacher for help.", "error")

    return render_template("student_access.html")

@app.route("/student-face-login", methods=["POST"])
def student_face_login():
    if not face_model_ready():
        return jsonify(error="Face sign-in is unavailable because the recognition model is not ready."), 503

    frames = request.files.getlist("frames")
    if len(frames) != 3:
        return jsonify(error="Capture three face frames and try again."), 400

    face_cascade = cv2.CascadeClassifier(HAAR_SAFE_PATH)
    if face_cascade.empty():
        app.logger.error("Student face login could not load the Haar Cascade file")
        return jsonify(error="Face detection is unavailable. Please use roll number and CNIC instead."), 503

    recognizer = cv2.face.LBPHFaceRecognizer_create()
    try:
        recognizer.read(TRAINER_PATH)
    except Exception:
        app.logger.exception("Could not load the face recognition model for student login")
        return jsonify(error="Face recognition is unavailable. Please use roll number and CNIC instead."), 503

    matches = {}
    for frame_file in frames:
        image_bytes = frame_file.read(2 * 1024 * 1024 + 1)
        if not image_bytes or len(image_bytes) > 2 * 1024 * 1024:
            return jsonify(error="A camera frame was empty or too large. Please try again."), 400
        image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return jsonify(error="A camera frame could not be read. Please try again."), 400

        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        detected_faces = face_cascade.detectMultiScale(
            gray, scaleFactor=1.15, minNeighbors=4, minSize=(80, 80)
        )
        if len(detected_faces) != 1:
            return jsonify(error="Show only your face clearly in the camera and try again."), 400

        x, y, width, height = detected_faces[0]
        face_image = cv2.resize(gray[y:y + height, x:x + width], (200, 200))
        label, distance = recognizer.predict(face_image)
        if distance < 58:
            matches[label] = matches.get(label, 0) + 1

    candidates = [employee_id for employee_id, count in matches.items() if count >= 2]
    if len(candidates) != 1:
        return jsonify(error="Your face was not confidently recognized. Try again or sign in with roll number and CNIC."), 401

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, name FROM employees WHERE id = %s",
            (candidates[0],)
        )
        student = cursor.fetchone()
    finally:
        conn.close()

    if student is None:
        app.logger.warning("Face model matched unregistered student ID %s", candidates[0])
        return jsonify(error="Your student account could not be found. Please use roll number and CNIC."), 401

    session.clear()
    session["_csrf_token"] = secrets.token_urlsafe(32)
    session["student_id"] = student[0]
    session["student_name"] = student[1]
    session.permanent = True
    return jsonify(redirect=url_for("student_dashboard"))

@app.route("/student-dashboard")
def student_dashboard():
    student_id = session.get("student_id")
    if not student_id:
        return redirect(url_for("student_access"))

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name, roll_no, section FROM employees WHERE id = %s",
            (student_id,)
        )
        student = cursor.fetchone()
        if student is None:
            session.clear()
            flash("This student account is no longer available. Please contact your teacher.", "error")
            return redirect(url_for("student_access"))

        cursor.execute("""
            SELECT timestamp, status, section, subject
            FROM attendance
            WHERE employee_id = %s
            ORDER BY DATE(timestamp) DESC, timestamp DESC
        """, (student_id,))
        attendance_records = [
            {
                "timestamp": str(timestamp),
                "status": (
                    "Present" if status in {"IN", "Present"}
                    else "Absent" if status == "ABSENT"
                    else "Previously absent (retaken)" if status == "RETAKEN_ABSENT"
                    else "Checked out"
                ),
                "section": section,
                "subject": subject
            }
            for timestamp, status, section, subject in cursor.fetchall()
        ]
    finally:
        conn.close()

    return render_template(
        "student_dashboard.html",
        student_name=student[0],
        roll_no=student[1] or "Not entered",
        section=student[2],
        attendance_records=attendance_records,
        present_count=sum(record["status"] == "Present" for record in attendance_records),
        absent_count=sum(record["status"] == "Absent" for record in attendance_records)
    )

@app.route("/student-logout", methods=["POST"])
def student_logout():
    session.clear()
    flash("You have signed out.", "success")
    return redirect(url_for("student_access"))

@app.route("/avatar/<int:emp_id>")
def get_avatar(emp_id):
    """Returns the primary face photo for an enrolled employee, or a stylized SVG avatar."""
    name = "User"
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT photo_path, name FROM employees WHERE id = %s", (emp_id,))
        row = cursor.fetchone()
        conn.close()

        if row and row[0]:
            name = row[1] or "User"
            path = row[0].strip()
            if os.path.isdir(path):
                files = sorted([f for f in os.listdir(path) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))])
                if files:
                    img_path = os.path.join(path, files[0])
                    if os.path.exists(img_path):
                        return send_file(img_path)
            elif os.path.isfile(path) and os.path.exists(path):
                return send_file(path)
    except Exception:
        pass

    initial = (name[:1] or "U").upper()
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" viewBox="0 0 100 100">
        <defs>
            <linearGradient id="grad" x1="0%" y1="0%" x2="100%" y2="100%">
                <stop offset="0%" stop-color="#0284c7"/>
                <stop offset="100%" stop-color="#4f46e5"/>
            </linearGradient>
        </defs>
        <rect width="100" height="100" rx="24" fill="url(#grad)"/>
        <text x="50" y="55" font-family="-apple-system,BlinkMacSystemFont,Inter,sans-serif" font-weight="700" font-size="42" fill="#ffffff" text-anchor="middle" dominant-baseline="middle">{initial}</text>
    </svg>'''
    return Response(svg, mimetype="image/svg+xml")

@app.route("/avatar_sample/<int:emp_id>/<int:sample_idx>")
def get_avatar_sample(emp_id, sample_idx):
    """Returns a specific physical camera angle sample photo for an enrolled employee."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT photo_path FROM employees WHERE id = %s", (emp_id,))
        row = cursor.fetchone()
        conn.close()

        if row and row[0]:
            path = row[0].strip()
            if os.path.isdir(path):
                files = sorted([f for f in os.listdir(path) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))])
                if files:
                    idx = sample_idx % len(files)
                    img_path = os.path.join(path, files[idx])
                    if os.path.exists(img_path):
                        return send_file(img_path)
            elif os.path.isfile(path) and os.path.exists(path):
                return send_file(path)
    except Exception:
        pass
    return redirect(f"/avatar/{emp_id}")

def generate_recognition_frames(cap, face_cascade, recognizer, people, logged_ids_today, section, session_id):
    """Stream a section camera and record one present check-in per student per day."""
    consecutive_matches = {}
    cached_faces = []
    frame_count = 0
    camera_read_failures = 0
    try:
        while True:
            success, frame = cap.read()
            if not success:
                camera_read_failures += 1
                if camera_read_failures >= 30:
                    app.logger.error("The camera stopped returning frames.")
                    break
                continue
            camera_read_failures = 0
            frame = cv2.flip(frame, 1)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            frame_count += 1
            if frame_count % 2 == 1 or not cached_faces:
                small_gray = cv2.resize(gray, (0, 0), fx=0.5, fy=0.5)
                detected = face_cascade.detectMultiScale(small_gray, scaleFactor=1.15, minNeighbors=4, minSize=(40, 40))
                cached_faces = [(x * 2, y * 2, w * 2, h * 2) for (x, y, w, h) in detected]

            detected_this_frame = set()
            for x, y, w, h in cached_faces:
                face_roi = cv2.resize(gray[y:y+h, x:x+w], (200, 200))
                label, distance = recognizer.predict(face_roi)
                name = people.get(label, "Unknown")
                if distance < 58 and name != "Unknown":
                    detected_this_frame.add(label)
                    consecutive_matches[label] = consecutive_matches.get(label, 0) + 1
                    box_color, display_label = (16, 185, 129), name
                    badge_subtext = "PRESENT TODAY" if label in logged_ids_today else "POSSIBLE MATCH"
                    if label not in logged_ids_today and consecutive_matches[label] >= 2:
                        try:
                            if record_attendance_once(label, section=section, session_id=session_id):
                                logged_ids_today.add(label)
                                badge_subtext = "PRESENT"
                            else:
                                badge_subtext = "ALREADY RECORDED"
                        except Exception:
                            app.logger.exception("Could not record face attendance for student id %s", label)
                            badge_subtext = "CHECK-IN FAILED"
                else:
                    box_color = (68, 68, 239)
                    display_label = f"Unknown ({distance:.0f})"
                    badge_subtext = "Try brighter light / face forward"

                cv2.rectangle(frame, (x, y), (x + w, y + h), box_color, 2)
                cv2.rectangle(frame, (x, y - 32), (x + w, y), box_color, -1)
                cv2.putText(frame, display_label, (x + 6, y - 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
                cv2.putText(frame, badge_subtext, (x + 6, y - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 255, 255), 1)

            for employee_id in list(consecutive_matches):
                if employee_id not in detected_this_frame:
                    consecutive_matches[employee_id] = max(0, consecutive_matches[employee_id] - 1)
            encoded, buffer = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
            if not encoded:
                app.logger.error("Could not encode a camera frame.")
                break
            yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buffer.tobytes() + b"\r\n"
    finally:
        cap.release()

@app.route("/video_feed")
def video_feed():
    if not face_model_ready():
        abort(503, description="Face recognition is not set up. Register a student first.")
    try:
        session_id = int(request.args.get("session_id", ""))
    except ValueError:
        abort(400, description="Start an attendance session for a section before opening the camera.")

    face_cascade = cv2.CascadeClassifier(HAAR_SAFE_PATH)
    if face_cascade.empty():
        abort(503, description="The face detection file could not be loaded.")
    recognizer = cv2.face.LBPHFaceRecognizer_create()
    try:
        recognizer.read(TRAINER_PATH)
    except Exception as error:
        app.logger.exception("Could not load the face recognition model")
        abort(503, description=f"The face recognition model could not be loaded: {error}")

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT section, status, attendance_date, subject FROM attendance_sessions WHERE id = %s",
            (session_id,)
        )
        attendance_session = cursor.fetchone()
        if attendance_session is None or attendance_session[1] != "OPEN":
            abort(409, description="This attendance session is not open.")
        section = attendance_session[0]
        attendance_date = str(attendance_session[2])
        attendance_subject = attendance_session[3]
        if not subject_is_owned_by(cursor, attendance_subject, session.get("teacher_id")):
            abort(403, description="Only the assigned teacher can scan attendance for this subject.")
        cursor.execute("SELECT id, name FROM employees WHERE section = %s", (section,))
        people = dict(cursor.fetchall())
        cursor.execute("""
            SELECT DISTINCT employee_id
            FROM attendance
            WHERE DATE(timestamp) = %s
              AND section = %s
              AND subject = %s
              AND status IN ('IN', 'Present')
        """, (attendance_date, section, attendance_subject))
        logged_ids_today = {row[0] for row in cursor.fetchall()}
    finally:
        conn.close()

    cap = cv2.VideoCapture(0, cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(0)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        cap.release()
        app.logger.error("Could not open webcam device 0 using available camera backends")
        abort(503, description="The camera is not available. Check its connection and close other apps using it.")
    return Response(
        generate_recognition_frames(cap, face_cascade, recognizer, people, logged_ids_today, section, session_id),
        mimetype="multipart/x-mixed-replace; boundary=frame"
    )

@app.route("/")
def index():
    allowed_pages = {"home", "take-attendance", "register-student", "view-attendance"}
    page = request.args.get("page", "home")
    if page not in allowed_pages:
        page = "home"
    requested_date = request.args.get("attendance_date", local_today())
    selected_date = parse_attendance_date(requested_date)
    if selected_date is None:
        selected_date = local_today()
        flash("Choose a valid date that is today or earlier.", "warning")

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        teacher_id = session.get("teacher_id")
        subjects = get_subject_names(cursor, teacher_id)
        cursor.execute("SELECT name FROM subjects WHERE created_by IS NULL ORDER BY name ASC")
        unassigned_subjects = [row[0] for row in cursor.fetchall()]
        selected_subject = find_subject(subjects, request.args.get("subject", "General"))
        if selected_subject is None:
            selected_subject = subjects[0] if subjects else ""
            if request.args.get("subject"):
                flash("That subject is not assigned to your teacher account.", "warning")
        cursor.execute("""
            SELECT id, name, photo_path, section, roll_no
            FROM employees
            ORDER BY section ASC, name ASC
        """)
        students = []
        for student_id, name, photo_path, section, roll_no in cursor.fetchall():
            if photo_path and os.path.isdir(photo_path):
                face_data_saved = any(
                    filename.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp"))
                    for filename in os.listdir(photo_path)
                )
            else:
                face_data_saved = bool(photo_path and os.path.isfile(photo_path))
            students.append({
                "id": student_id,
                "name": name,
                "section": section,
                "roll_no": roll_no or "",
                "face_data_saved": face_data_saved
            })
        cursor.execute("""
            SELECT id, section
            FROM attendance_sessions
            WHERE attendance_date = %s AND subject = %s AND status = 'COMPLETE'
        """, (selected_date, selected_subject))
        completed_sessions = {section: session_id for session_id, section in cursor.fetchall()}
        cursor.execute("""
            SELECT employees.name, employees.id, attendance.timestamp, attendance.section,
                   employees.roll_no, attendance.status
            FROM attendance
            JOIN employees ON attendance.employee_id = employees.id
            WHERE DATE(attendance.timestamp) = %s
              AND attendance.subject = %s
              AND attendance.status IN ('IN', 'Present', 'ABSENT', 'RETAKEN_ABSENT')
            ORDER BY attendance.section ASC, attendance.timestamp ASC, employees.name ASC
        """, (selected_date, selected_subject))
        today_attendances = [
            {
                "name": name,
                "id": employee_id,
                "timestamp": timestamp,
                "section": section,
                "roll_no": roll_no or "",
                "status": (
                    "Previously absent (retaken)"
                    if status == "RETAKEN_ABSENT"
                    else "Absent" if status == "ABSENT"
                    else "Present"
                )
            }
            for name, employee_id, timestamp, section, roll_no, status in cursor.fetchall()
        ]
        active_session = None
        requested_session_id = request.args.get("attendance_session_id", "")
        if requested_session_id:
            try:
                cursor.execute("""
                    SELECT id, section, subject
                    FROM attendance_sessions
                    WHERE id = %s AND status = 'OPEN'
                      AND attendance_date = %s
                """, (int(requested_session_id), selected_date))
                session_row = cursor.fetchone()
                if session_row and session_row[2] == selected_subject:
                    active_session = {
                        "id": session_row[0],
                        "section": session_row[1],
                        "subject": session_row[2]
                    }
            except ValueError:
                flash("That attendance session is not available.", "warning")
    finally:
        conn.close()
    return render_template(
        "dashboard.html",
        students=students,
        user_count=len(students),
        today_attendances=today_attendances,
        today_count=len({
            record["id"] for record in today_attendances
            if record["status"] == "Present"
        }),
        today_record_count=len(today_attendances),
        sections=SECTIONS,
        section_counts={
            section: sum(
                record["section"] == section and record["status"] == "Present"
                for record in today_attendances
            )
            for section in SECTIONS
        },
        active_session=active_session,
        completed_sessions=completed_sessions,
        subjects=subjects,
        unassigned_subjects=unassigned_subjects,
        selected_subject=selected_subject,
        selected_date=selected_date,
        today_date=local_today(),
        present_count=sum(record["status"] == "Present" for record in today_attendances),
        absent_count=sum(record["status"] == "Absent" for record in today_attendances),
        model_trained=face_model_ready(),
        db_status=get_db_status(),
        teacher_name=session.get("teacher_name", "Teacher"),
        page=page
    )

@app.route("/add_person", methods=["POST"])
def add_person():
    name = request.form.get("name", "").strip()
    section_value = request.form.get("section", "")
    roll_no = request.form.get("roll_no", "").strip().upper()
    cnic = re.sub(r"[-\s]", "", request.form.get("cnic", ""))
    if not name:
        flash("Please enter a student name.", "error")
        return redirect(url_for("index", page="register-student"))

    try:
        section = int(section_value)
    except ValueError:
        flash("Choose Section 1, 2, or 3.", "error")
        return redirect(url_for("index", page="register-student"))
    if section not in SECTIONS:
        flash("Choose Section 1, 2, or 3.", "error")
        return redirect(url_for("index", page="register-student"))
    if not re.fullmatch(r"[A-Z0-9/-]{1,30}", roll_no):
        flash("Enter a valid roll number using up to 30 letters, numbers, dashes, or slashes.", "error")
        return redirect(url_for("index", page="register-student"))
    if not re.fullmatch(r"\d{13}", cnic):
        flash("Enter the student's 13-digit CNIC, with or without dashes.", "error")
        return redirect(url_for("index", page="register-student"))

    if not is_safe_person_name(name):
        flash("Enter a valid student name. Avoid file path symbols and reserved names such as CON or NUL.", "error")
        return redirect(url_for("index", page="register-student"))

    if is_person_in_db(name):
        flash(f"'{name}' is already in the student list.", "warning")
        return redirect(url_for("index", page="register-student"))

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM employees WHERE roll_no = %s OR cnic = %s",
            (roll_no, cnic)
        )
        duplicate = cursor.fetchone()
    finally:
        conn.close()
    if duplicate:
        flash(f"The roll number or CNIC is already registered to {duplicate[0]}.", "warning")
        return redirect(url_for("index", page="register-student"))

    capture_method = request.form.get("capture_method", "camera")
    if capture_method not in {"camera", "gallery"}:
        flash("Choose camera capture or a gallery photo.", "error")
        return redirect(url_for("index", page="register-student"))

    uploaded_image_paths = []
    if capture_method == "gallery":
        uploaded_image_paths, upload_error = stage_gallery_uploads(request.files.getlist("face_images"))
        if upload_error:
            flash(upload_error, "error")
            return redirect(url_for("index", page="register-student"))

    try:
        capture_result = subprocess.run(
            [
                sys.executable,
                os.path.join(APP_DIR, "recognition.py"),
                name,
                str(section),
                roll_no
            ],
            input=json.dumps({"cnic": cnic, "image_paths": uploaded_image_paths}),
            text=True,
            check=True,
            capture_output=True,
            cwd=APP_DIR
        )
        flash(f"'{name}' (Roll {roll_no}) and the face photos were saved in Section {section}.", "success")
        model_status = next(
            (
                line.partition(":")[2].strip()
                for line in capture_result.stdout.splitlines()
                if line.startswith("FACE_MODEL_STATUS:")
            ),
            None
        )
        if model_status and model_status != "ready":
            flash(
                "The student is saved, but the face model needs attention before recognition: "
                f"{model_status.removeprefix('warning:').strip()}",
                "warning"
            )
    except subprocess.CalledProcessError as e:
        output_lines = (e.stdout or "").splitlines() + (e.stderr or "").splitlines()
        diagnostic = next(
            (line.strip() for line in reversed(output_lines) if "❌" in line or line.startswith("ERROR:")),
            None
        )
        if diagnostic:
            app.logger.warning("Student enrollment failed: %s", diagnostic)
            flash(f"Student was not saved: {diagnostic}", "error")
        else:
            app.logger.exception("Student enrollment failed with exit code %s", e.returncode)
            flash(
                "Student was not saved because face enrollment did not complete. "
                "Check the laptop camera, or choose one clear photo showing exactly one face.",
                "error"
            )
    except Exception as e:
        flash(f"Could not register student: {e}", "error")
    finally:
        for temporary_path in uploaded_image_paths:
            try:
                os.remove(temporary_path)
            except OSError:
                app.logger.exception("Could not remove temporary gallery photo %s", temporary_path)

    return redirect(url_for("index", page="register-student"))

@app.route("/replace_face_photos/<int:student_id>", methods=["POST"])
def replace_face_photos(student_id):
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name, section, roll_no FROM employees WHERE id = %s",
            (student_id,)
        )
        student = cursor.fetchone()
    finally:
        conn.close()
    if student is None:
        flash("That student is no longer registered.", "error")
        return redirect(url_for("index", page="register-student"))

    image_paths, upload_error = stage_gallery_uploads(request.files.getlist("face_images"))
    if upload_error:
        flash(upload_error, "error")
        return redirect(url_for("index", page="register-student"))

    name, section, roll_no = student
    try:
        subprocess.run(
            [
                sys.executable,
                os.path.join(APP_DIR, "recognition.py"),
                name,
                str(section),
                roll_no or ""
            ],
            input=json.dumps({"operation": "replace_gallery", "image_paths": image_paths}),
            text=True,
            check=True,
            cwd=APP_DIR
        )
        flash(
            f"Face photos were replaced for {name}. The recognition model was updated; name, roll number, CNIC, and section were unchanged.",
            "success"
        )
    except subprocess.CalledProcessError as error:
        flash(f"Face photos could not be added: {error}", "error")
    except Exception as error:
        app.logger.exception("Could not add face photos for student id %s", student_id)
        flash(f"Could not update face photos: {error}", "error")
    finally:
        for temporary_path in image_paths:
            try:
                os.remove(temporary_path)
            except OSError:
                app.logger.exception("Could not remove temporary gallery photo %s", temporary_path)
    return redirect(url_for("index", page="register-student"))

@app.route("/start_section_attendance", methods=["POST"])
def start_section_attendance():
    selected_date = parse_attendance_date(request.form.get("attendance_date", local_today()))
    if selected_date is None:
        flash("Choose a valid date that is today or earlier.", "error")
        return redirect(url_for("index", page="take-attendance"))
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        subjects = get_subject_names(cursor, session.get("teacher_id"))
        selected_subject = find_subject(subjects, request.form.get("subject", ""))
    finally:
        conn.close()
    if selected_subject is None:
        flash("Choose a subject from the saved subject list before starting attendance.", "error")
        return redirect(url_for("index", page="take-attendance", attendance_date=selected_date))

    try:
        section = int(request.form.get("section", ""))
    except ValueError:
        flash("Choose Section 1, 2, or 3 before starting attendance.", "error")
        return redirect(url_for("index", page="take-attendance"))
    if section not in SECTIONS:
        flash("Choose Section 1, 2, or 3 before starting attendance.", "error")
        return redirect(url_for("index", page="take-attendance"))
    if not face_model_ready():
        flash("Face recognition is not set up. Register students and capture face photos first.", "error")
        return redirect(url_for("index", page="take-attendance"))

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        if hasattr(conn, "begin_immediate"):
            conn.begin_immediate()
        else:
            conn.start_transaction()
        cursor.execute("SELECT COUNT(*) FROM employees WHERE section = %s", (section,))
        roster_count = cursor.fetchone()[0]
        if not roster_count:
            conn.rollback()
            flash(f"There are no registered students in Section {section}.", "warning")
            return redirect(url_for("index", page="take-attendance"))

        cursor.execute("""
            SELECT id, status, teacher_id
            FROM attendance_sessions
            WHERE section = %s AND attendance_date = %s AND subject = %s
        """, (section, selected_date, selected_subject))
        existing = cursor.fetchone()
        if existing:
            conn.rollback()
            if existing[1] == "OPEN":
                cursor.execute(
                    "SELECT id FROM employees WHERE section = %s",
                    (section,)
                )
                current_student_ids = {row[0] for row in cursor.fetchall()}
                cursor.execute(
                    "SELECT employee_id FROM attendance_session_students WHERE session_id = %s",
                    (existing[0],)
                )
                snapshotted_student_ids = {row[0] for row in cursor.fetchall()}
                missing_student_ids = current_student_ids - snapshotted_student_ids
                if missing_student_ids:
                    cursor.executemany(
                        "INSERT INTO attendance_session_students (session_id, employee_id) VALUES (%s, %s)",
                        [(existing[0], student_id) for student_id in missing_student_ids]
                    )
                    conn.commit()
                return redirect(url_for(
                    "index",
                    attendance_date=selected_date,
                    subject=selected_subject,
                    attendance_session_id=existing[0],
                    page="take-attendance"
                ))
            if existing[1] == "OPEN":
                flash(f"Section {section} already has an open attendance session.", "warning")
            else:
                flash(
                    f"Section {section} {selected_subject} attendance has already been completed for {selected_date}.",
                    "warning"
                )
            return redirect(url_for(
                "index", attendance_date=selected_date, subject=selected_subject, page="take-attendance"
            ))

        cursor.execute("""
            INSERT INTO attendance_sessions (section, attendance_date, subject, status, teacher_id)
            VALUES (%s, %s, %s, 'OPEN', %s)
        """, (section, selected_date, selected_subject, session.get("teacher_id")))
        session_id = cursor.lastrowid
        cursor.execute("SELECT id FROM employees WHERE section = %s", (section,))
        cursor.executemany(
            "INSERT INTO attendance_session_students (session_id, employee_id) VALUES (%s, %s)",
            [(session_id, row[0]) for row in cursor.fetchall()]
        )
        conn.commit()
    except Exception:
        conn.rollback()
        app.logger.exception("Could not start attendance session for Section %s", section)
        flash("The attendance session could not be started. Please try again.", "error")
        return redirect(url_for("index", page="take-attendance"))
    finally:
        conn.close()

    flash(
        f"Section {section} attendance for {selected_date} is open. "
        "Finish the session to mark remaining students absent.",
        "success"
    )
    return redirect(url_for(
        "index",
        attendance_date=selected_date,
        subject=selected_subject,
        attendance_session_id=session_id,
        page="take-attendance"
    ))

@app.route("/add_subject", methods=["POST"])
def add_subject():
    subject_name = " ".join(request.form.get("subject_name", "").split())
    selected_date = parse_attendance_date(request.form.get("attendance_date", local_today()))
    if selected_date is None:
        selected_date = local_today()
    if (
        not subject_name
        or len(subject_name) > 100
        or not any(character.isalnum() for character in subject_name)
        or any(not (character.isalnum() or character in " &().'-") for character in subject_name)
    ):
        flash("Enter a valid subject name (up to 100 letters, numbers, spaces, or basic punctuation).", "error")
        return redirect(url_for("index", attendance_date=selected_date, page="take-attendance"))

    conn = get_db_connection()
    subject_for_redirect = None
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT created_by FROM subjects WHERE name = %s", (subject_name,))
        existing_subject = cursor.fetchone()
        if existing_subject:
            if existing_subject[0] == session.get("teacher_id"):
                flash(f"'{subject_name}' is already in your subject list.", "warning")
            elif existing_subject[0] is None:
                flash(f"'{subject_name}' has no teacher yet. Claim it if you teach it.", "warning")
            else:
                flash("A different teacher already owns that subject.", "warning")
        else:
            cursor.execute(
                "INSERT INTO subjects (name, created_by) VALUES (%s, %s)",
                (subject_name, session.get("teacher_id"))
            )
            conn.commit()
            subject_for_redirect = subject_name
            flash(f"Subject '{subject_name}' was added.", "success")
    except Exception:
        conn.rollback()
        app.logger.exception("Could not add subject %s", subject_name)
        flash("The subject could not be added. Please try again.", "error")
    finally:
        conn.close()
    return redirect(url_for(
        "index",
        attendance_date=selected_date,
        subject=subject_for_redirect,
        page="take-attendance"
    ))

@app.route("/claim_subject", methods=["POST"])
def claim_subject():
    subject_name = " ".join(request.form.get("subject_name", "").split())
    selected_date = parse_attendance_date(request.form.get("attendance_date", local_today()))
    if selected_date is None:
        selected_date = local_today()
    if not subject_name:
        flash("Choose an unassigned subject to claim.", "error")
        return redirect(url_for("index", page="take-attendance", attendance_date=selected_date))

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE subjects SET created_by = %s WHERE name = %s AND created_by IS NULL",
            (session.get("teacher_id"), subject_name)
        )
        claimed = cursor.rowcount == 1
        conn.commit()
    except Exception:
        conn.rollback()
        app.logger.exception("Could not assign subject %s to teacher %s", subject_name, session.get("teacher_id"))
        flash("The subject could not be assigned. Please try again.", "error")
        return redirect(url_for("index", page="take-attendance", attendance_date=selected_date))
    finally:
        conn.close()

    if claimed:
        flash(f"You are now responsible for attendance in '{subject_name}'.", "success")
        return redirect(url_for(
            "index",
            attendance_date=selected_date,
            subject=subject_name,
            page="take-attendance"
        ))
    flash("That subject has already been claimed or does not exist.", "warning")
    return redirect(url_for("index", page="take-attendance", attendance_date=selected_date))

@app.route("/finish_section_attendance", methods=["POST"])
def finish_section_attendance():
    try:
        session_id = int(request.form.get("session_id", ""))
    except ValueError:
        flash("The attendance session is invalid.", "error")
        return redirect(url_for("index", page="take-attendance"))

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        if hasattr(conn, "begin_immediate"):
            conn.begin_immediate()
            cursor.execute("""
                SELECT section, status, teacher_id, attendance_date, subject
                FROM attendance_sessions
                WHERE id = %s
            """, (session_id,))
        else:
            conn.start_transaction()
            cursor.execute("""
                SELECT section, status, teacher_id, attendance_date, subject
                FROM attendance_sessions
                WHERE id = %s
                FOR UPDATE
            """, (session_id,))
        attendance_session = cursor.fetchone()
        if attendance_session is None:
            conn.rollback()
            flash("This attendance session is not available.", "error")
            return redirect(url_for("index", page="take-attendance"))
        section, status, _, attendance_date, subject = attendance_session
        if status != "OPEN":
            conn.rollback()
            flash(f"Section {section} attendance has already been completed.", "warning")
            return redirect(url_for("index", page="take-attendance"))
        if not subject_is_owned_by(cursor, subject, session.get("teacher_id")):
            conn.rollback()
            flash("Only the assigned teacher can finish attendance for this subject.", "error")
            return redirect(url_for("index", page="take-attendance"))

        cursor.execute(
            "SELECT employee_id FROM attendance_session_students WHERE session_id = %s",
            (session_id,)
        )
        section_students = [row[0] for row in cursor.fetchall()]
        cursor.execute("""
            SELECT DISTINCT employee_id
            FROM attendance
            WHERE session_id = %s
              AND status IN ('IN', 'Present')
        """, (session_id,))
        present_ids = {row[0] for row in cursor.fetchall()}
        present_ids.intersection_update(section_students)
        absent_ids = [student_id for student_id in section_students if student_id not in present_ids]
        for student_id in absent_ids:
            cursor.execute("""
                INSERT INTO attendance (employee_id, timestamp, status, section, session_id, subject)
                    VALUES (%s, %s, 'ABSENT', %s, %s, %s)
            """, (
                student_id,
                f"{str(attendance_date)} {datetime.now().strftime('%H:%M:%S')}",
                section,
                session_id,
                subject
            ))
        cursor.execute("""
            UPDATE attendance_sessions
            SET status = 'COMPLETE', completed_at = CURRENT_TIMESTAMP
            WHERE id = %s AND status = 'OPEN'
        """, (session_id,))
        if cursor.rowcount != 1:
            raise RuntimeError("Attendance session changed before it could be completed.")
        conn.commit()
    except Exception:
        conn.rollback()
        app.logger.exception("Could not complete attendance session %s", session_id)
        flash("Attendance could not be finalized. No students were marked absent.", "error")
        return redirect(url_for("index", page="take-attendance"))
    finally:
        conn.close()

    flash(
        f"Section {section} {subject} attendance for {attendance_date} is complete: "
        f"{len(present_ids)} present and {len(absent_ids)} absent.",
        "success"
    )
    return redirect(url_for(
        "index", attendance_date=str(attendance_date), subject=subject, page="view-attendance"
    ))

@app.route("/retake_section_attendance", methods=["POST"])
def retake_section_attendance():
    try:
        session_id = int(request.form.get("session_id", ""))
    except ValueError:
        flash("The attendance session is invalid.", "error")
        return redirect(url_for("index", page="take-attendance"))

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        if hasattr(conn, "begin_immediate"):
            conn.begin_immediate()
            cursor.execute(
                "SELECT section, status, teacher_id, attendance_date, subject FROM attendance_sessions WHERE id = %s",
                (session_id,)
            )
        else:
            conn.start_transaction()
            cursor.execute(
                "SELECT section, status, teacher_id, attendance_date, subject FROM attendance_sessions WHERE id = %s FOR UPDATE",
                (session_id,)
            )
        row = cursor.fetchone()
        if row is None:
            conn.rollback()
            flash("This attendance session is not available.", "error")
            return redirect(url_for("index", page="take-attendance"))
        section, status, _, attendance_date, subject = row
        if status != "COMPLETE":
            conn.rollback()
            flash("Only a completed attendance session can be retaken.", "warning")
            return redirect(url_for("index", page="take-attendance"))
        if not subject_is_owned_by(cursor, subject, session.get("teacher_id")):
            conn.rollback()
            flash("Only the assigned teacher can retake attendance for this subject.", "error")
            return redirect(url_for("index", page="take-attendance"))

        cursor.execute(
            "UPDATE attendance SET status = 'RETAKEN_ABSENT' WHERE session_id = %s AND status = 'ABSENT'",
            (session_id,)
        )
        cursor.execute(
            "UPDATE attendance_sessions SET status = 'OPEN', completed_at = NULL WHERE id = %s AND status = 'COMPLETE'",
            (session_id,)
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Attendance session changed before it could be reopened.")
        conn.commit()
    except Exception:
        conn.rollback()
        app.logger.exception("Could not reopen attendance session %s", session_id)
        flash("The attendance session could not be reopened. Please try again.", "error")
        return redirect(url_for("index", page="take-attendance"))
    finally:
        conn.close()
    flash(
        f"Section {section} attendance for {attendance_date} is open again. "
        f"{subject} present check-ins and the prior absence history were kept; verify students and finish the session when done.",
        "success"
    )
    return redirect(url_for(
        "index",
        attendance_date=str(attendance_date),
        subject=subject,
        attendance_session_id=session_id,
        page="take-attendance"
    ))

@app.route("/update_section", methods=["POST"])
def update_section():
    flash("Student details and section cannot be changed after registration. Only face photos can be replaced.", "warning")
    return redirect(url_for("index", page="register-student"))

@app.route("/train_model", methods=["POST"])
def retrain_model_route():
    try:
        success, msg = train_model()
        if success:
            flash(f"Face recognition data updated: {msg}", "success")
        else:
            flash(f"Notice: {msg}", "warning")
    except Exception as e:
        flash(f"Error training model: {e}", "error")
    return redirect(url_for("index", page="register-student"))

@app.route("/save_to_sql", methods=["POST"])
def save_to_sql():
    if not os.path.exists(EXCEL_PATH):
        flash("Excel backup file not found. Please enroll a user first.", "error")
        return redirect(url_for("index", page="register-student"))

    try:
        subprocess.run(
            [sys.executable, os.path.join(APP_DIR, "save_sql.py")],
            check=True,
            cwd=APP_DIR
        )
        flash("Excel face logs successfully synchronized with database.", "success")
    except subprocess.CalledProcessError as e:
        flash(f"SQL synchronization error: {e}", "error")

    try:
        subprocess.run(
            [sys.executable, os.path.join(APP_DIR, "train.py")],
            check=True,
            cwd=APP_DIR
        )
        flash("Face recognition model retrained successfully.", "success")
    except subprocess.CalledProcessError as e:
        flash(f"Model training notice: {e}", "warning")

    return redirect(url_for("index", page="register-student"))

@app.route("/delete_user", methods=["POST"])
def delete_user():
    flash("Registered student records cannot be removed or edited here. Only face photos can be replaced.", "warning")
    return redirect(url_for("index", page="register-student"))

@app.route("/export_csv")
def export_csv():
    """Generates and downloads a CSV of all attendance logs."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Log ID", "Student Name", "Student ID", "Section", "Subject", "Date and Time", "Status"])

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT attendance.id, employees.name, employees.id, attendance.section, attendance.subject, attendance.timestamp, attendance.status
            FROM attendance
            JOIN employees ON attendance.employee_id = employees.id
            ORDER BY DATE(attendance.timestamp) DESC, attendance.section ASC, attendance.timestamp ASC
        """)
        for row in cursor.fetchall():
            status = {
                "IN": "Present",
                "Present": "Present",
                "ABSENT": "Absent",
                "RETAKEN_ABSENT": "Previously absent (retaken)",
                "OUT": "Checked out"
            }.get(row[6], row[6])
            writer.writerow([row[0], row[1], f"EMP-{row[2]:04d}", row[3], row[4], str(row[5]), status])
    except Exception:
        app.logger.exception("Could not export attendance records")
        abort(503, description="Attendance records could not be loaded. Please try again.")
    finally:
        if conn is not None:
            conn.close()

    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment;filename=Smart_Attendance_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"}
    )

@app.route("/api/status")
def api_status():
    """Returns live database and face-model status."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT DISTINCT name FROM employees ORDER BY name ASC")
        employees = [row[0] for row in cursor.fetchall()]
        cursor.execute("""
            SELECT COUNT(DISTINCT employee_id)
            FROM attendance
            WHERE DATE(timestamp) = CURDATE()
              AND status IN ('IN', 'Present')
        """)
        today_count = cursor.fetchone()[0] or 0
        cursor.execute("""
            SELECT section, COUNT(DISTINCT employee_id)
            FROM attendance
            WHERE DATE(timestamp) = CURDATE()
              AND status IN ('IN', 'Present')
            GROUP BY section
        """)
        section_counts = {section: count for section, count in cursor.fetchall()}
        cursor.execute("""
            SELECT COUNT(DISTINCT employee_id)
            FROM attendance
            WHERE DATE(timestamp) = CURDATE() AND status = 'ABSENT'
        """)
        absent_count = cursor.fetchone()[0] or 0
    finally:
        conn.close()
    return jsonify({
        "status": "online",
        "user_count": len(employees),
        "today_count": today_count,
        "absent_count": absent_count,
        "section_counts": {str(section): section_counts.get(section, 0) for section in SECTIONS},
        "employees": employees,
        "model_trained": face_model_ready(),
        "db_info": get_db_status()
    })

if __name__ == "__main__":
    app_url = f"http://127.0.0.1:{APP_PORT}/teacher-access"
    print(f"Laptop-only Smart Attendance is available at {app_url}", flush=True)
    threading.Timer(
        1.5,
        lambda: webbrowser.open(app_url)
    ).start()
    app.run(host="127.0.0.1", port=APP_PORT, threaded=True, use_reloader=False)
