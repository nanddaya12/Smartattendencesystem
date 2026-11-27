import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
import cv2
import json
import os
import time
import shutil
import tempfile
import openpyxl
import re
import logging
from common_paths import FACES_DIR, HAAR_ORIGINAL_PATH, HAAR_SAFE_PATH, EXCEL_PATH, is_safe_person_name
from db_utils import is_person_in_db, get_db_connection
from train import train_model

# Ensure Haar Cascade XML is available in safe path
if not os.path.exists(HAAR_ORIGINAL_PATH):
    print(f"❌ Haar Cascade XML file not found!\nExpected path: {HAAR_ORIGINAL_PATH}")
    sys.exit(1)

if not os.path.exists(HAAR_SAFE_PATH):
    shutil.copyfile(HAAR_ORIGINAL_PATH, HAAR_SAFE_PATH)

def write_to_excel(person_name, photo_paths):
    """Updates the Excel backup log with newly captured face photo paths."""
    os.makedirs(os.path.dirname(EXCEL_PATH), exist_ok=True)

    if os.path.exists(EXCEL_PATH):
        wb = openpyxl.load_workbook(EXCEL_PATH)
        sheet = wb.active
    else:
        wb = openpyxl.Workbook()
        sheet = wb.active
        sheet.append(["name", "photo_path"])

    for path in photo_paths:
        sheet.append([person_name, path])

    wb.save(EXCEL_PATH)
    print(f"📁 Excel log successfully updated at: {EXCEL_PATH}")

def save_to_mysql_realtime(person_name, folder_or_primary_path, section=1, roll_no=None, cnic=None):
    """Saves or updates employee record in the database with their face dataset folder."""
    if section not in (1, 2, 3):
        raise ValueError("Section must be 1, 2, or 3.")
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM employees WHERE name = %s", (person_name,))
        row = cursor.fetchone()
        if row is None:
            cursor.execute(
                "INSERT INTO employees (name, photo_path, section, roll_no, cnic) VALUES (%s, %s, %s, %s, %s)",
                (person_name, folder_or_primary_path, section, roll_no, cnic)
            )
            print(f"✅ Enrolled new employee '{person_name}' in database.")
        else:
            cursor.execute(
                "UPDATE employees SET photo_path = %s, section = %s, roll_no = %s, cnic = %s WHERE id = %s",
                (folder_or_primary_path, section, roll_no, cnic, row[0])
            )
            print(f"✅ Updated biometric photo path for '{person_name}'.")

        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"❌ Real-time database save error: {e}")
        return False

def finish_enrollment(person_name, person_folder, photo_paths, section, roll_no, cnic):
    """Save a student before retraining; model failures must not report saved data as lost."""
    if not save_to_mysql_realtime(person_name, person_folder, section, roll_no, cnic):
        print("❌ Student could not be saved to the database.")
        return False

    print("STUDENT_SAVED: Student details and face photo path were saved.")
    try:
        write_to_excel(person_name, photo_paths)
    except Exception as e:
        print(f"⚠️ Face photos were saved, but the Excel backup could not be updated: {e}")

    print("🧠 Automatically updating biometric model...")
    train_success, train_msg = train_model()
    if train_success:
        print(f"🚀 Model training completed: {train_msg}")
        print("FACE_MODEL_STATUS: ready")
    else:
        print(f"⚠️ Model training notice: {train_msg}")
        print(f"FACE_MODEL_STATUS: warning: {train_msg}")
    return True

def capture_faces_and_train(person_name, save_dir=FACES_DIR, count=15, section=1, roll_no=None, cnic=None):
    """Captures optimal face samples from webcam, saves to DB, and trains the model."""
    person_name = person_name.strip()
    if not is_safe_person_name(person_name):
        print("❌ Error: Enter a valid name without file path symbols.")
        return False
    if section not in (1, 2, 3):
        print("❌ Error: Section must be 1, 2, or 3.")
        return False

    cam = cv2.VideoCapture(0)
    if not cam.isOpened():
        print("❌ Error: Unable to access camera. Please check your webcam connection.")
        cam.release()
        return False

    face_cascade = cv2.CascadeClassifier(HAAR_SAFE_PATH)
    if face_cascade.empty():
        print(f"❌ Error: Failed to load Haar Cascade from {HAAR_SAFE_PATH}")
        cam.release()
        return False

    person_folder = os.path.join(save_dir, person_name)
    os.makedirs(person_folder, exist_ok=True)
    print(f"📁 Saving face dataset to: {person_folder}")

    i = 0
    photo_paths = []
    print(f"📷 Capturing {count} face samples for '{person_name}'... Press ESC to stop.")

    window_name = f"Smart Attendance - Enroll {person_name} (Press ESC to Cancel)"
    cv2.namedWindow(window_name, cv2.WINDOW_AUTOSIZE)

    last_capture_time = 0
    capture_interval = 0.25  # seconds between captures to ensure angle variety
    camera_read_failures = 0

    while i < count:
        ret, frame = cam.read()
        if not ret:
            camera_read_failures += 1
            if camera_read_failures >= 30:
                print("❌ Camera stopped returning frames.")
                break
            time.sleep(0.05)
            continue
        camera_read_failures = 0

        frame = cv2.flip(frame, 1)
        h_frame, w_frame = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=5, minSize=(100, 100))

        # Top dark HUD banner
        cv2.rectangle(frame, (0, 0), (w_frame, 55), (15, 23, 42), -1)
        progress_pct = int((i / count) * 100)
        cv2.putText(frame, f"BIOMETRIC ENROLLMENT: {person_name.upper()}", (18, 26),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 220, 255), 2)
        cv2.putText(frame, f"Samples: {i}/{count} ({progress_pct}%) | Turn head slightly for varied angles", (18, 46),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (200, 215, 235), 1)

        # Bottom Progress Bar
        bar_width = int((w_frame - 40) * (i / count))
        cv2.rectangle(frame, (20, h_frame - 22), (w_frame - 20, h_frame - 10), (30, 41, 59), -1)
        if bar_width > 0:
            cv2.rectangle(frame, (20, h_frame - 22), (20 + bar_width, h_frame - 10), (16, 185, 129), -1)

        current_time = time.time()
        for (x, y, w, h) in faces:
            # Sleek bounding corners
            corner_len = int(w * 0.15)
            # Corner accents
            color = (0, 255, 128) if (current_time - last_capture_time) >= capture_interval else (180, 180, 180)
            cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
            cv2.putText(frame, f"Angle #{i+1}", (x, y - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)

            if (current_time - last_capture_time) >= capture_interval:
                face_img = cv2.resize(gray[y:y+h, x:x+w], (200, 200))
                filepath = os.path.join(person_folder, f"{person_name}_{i}.jpg")
                if not cv2.imwrite(filepath, face_img):
                    print(f"❌ Could not save face photo: {filepath}")
                    continue
                photo_paths.append(filepath)
                print(f"✅ Sample {i+1}/{count} saved: {filepath}")
                i += 1
                last_capture_time = current_time
            break

        cv2.imshow(window_name, frame)
        key = cv2.waitKey(1) & 0xFF
        if key == 27 or key == ord('q'):
            print("⚠️ Enrollment aborted by user.")
            break

    cam.release()
    cv2.destroyAllWindows()

    if len(photo_paths) == 0:
        print("❌ No face photos captured.")
        return False

    print(f"🎉 Successfully captured {len(photo_paths)} face images for '{person_name}'.")
    return finish_enrollment(person_name, person_folder, photo_paths, section, roll_no, cnic)

def register_gallery_faces(person_name, image_paths, save_dir=FACES_DIR, section=1, roll_no=None, cnic=None):
    """Enroll one face from each selected gallery photo, then train the model."""
    person_name = person_name.strip()
    if not is_safe_person_name(person_name):
        print("❌ Error: Enter a valid name without file path symbols.")
        return False
    if section not in (1, 2, 3):
        print("❌ Error: Section must be 1, 2, or 3.")
        return False
    if not image_paths or len(image_paths) > 5:
        print("❌ Error: Choose between 1 and 5 gallery photos.")
        return False

    face_cascade = cv2.CascadeClassifier(HAAR_SAFE_PATH)
    if face_cascade.empty():
        print(f"❌ Error: Failed to load Haar Cascade from {HAAR_SAFE_PATH}")
        return False

    face_crops = []
    for image_path in image_paths:
        image = cv2.imread(image_path, cv2.IMREAD_COLOR)
        if image is None:
            print("❌ Error: A selected gallery photo could not be opened.")
            return False
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(
            gray, scaleFactor=1.2, minNeighbors=5, minSize=(80, 80)
        )
        if len(faces) != 1:
            print("❌ Each gallery photo must show exactly one clear face.")
            return False
        x, y, width, height = faces[0]
        face_crops.append(cv2.resize(gray[y:y + height, x:x + width], (200, 200)))

    person_folder = os.path.join(save_dir, person_name)
    os.makedirs(person_folder, exist_ok=True)
    photo_paths = []
    for index, face_crop in enumerate(face_crops):
        filepath = os.path.join(person_folder, f"{person_name}_{index}.jpg")
        if not cv2.imwrite(filepath, face_crop):
            print(f"❌ Could not save face photo: {filepath}")
            return False
        photo_paths.append(filepath)

    print(f"🎉 Processed {len(photo_paths)} gallery face photo(s) for '{person_name}'.")
    return finish_enrollment(person_name, person_folder, photo_paths, section, roll_no, cnic)

def append_gallery_faces(person_name, image_paths):
    """Add extra gallery samples to an enrolled student without replacing existing photos."""
    person_name = person_name.strip()
    if not is_safe_person_name(person_name):
        print("❌ Error: Invalid student name.")
        return False
    if not image_paths or len(image_paths) > 5:
        print("❌ Error: Choose between 1 and 5 gallery photos.")
        return False

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, photo_path FROM employees WHERE name = %s",
            (person_name,)
        )
        student = cursor.fetchone()
    finally:
        conn.close()
    if student is None:
        print("❌ Error: Student is not registered.")
        return False

    employee_id, existing_path = student
    person_folder = existing_path if existing_path and os.path.isdir(existing_path) else os.path.join(FACES_DIR, person_name)
    face_cascade = cv2.CascadeClassifier(HAAR_SAFE_PATH)
    if face_cascade.empty():
        print(f"❌ Error: Failed to load Haar Cascade from {HAAR_SAFE_PATH}")
        return False

    face_crops = []
    for image_path in image_paths:
        image = cv2.imread(image_path, cv2.IMREAD_COLOR)
        if image is None:
            print("❌ Error: A selected gallery photo could not be opened.")
            return False
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(
            gray, scaleFactor=1.2, minNeighbors=5, minSize=(80, 80)
        )
        if len(faces) != 1:
            print("❌ Each gallery photo must show exactly one clear face.")
            return False
        x, y, width, height = faces[0]
        face_crops.append(cv2.resize(gray[y:y + height, x:x + width], (200, 200)))

    os.makedirs(person_folder, exist_ok=True)
    existing_indices = []
    for filename in os.listdir(person_folder):
        match = re.fullmatch(re.escape(person_name) + r"_(\d+)\.jpg", filename, re.IGNORECASE)
        if match:
            existing_indices.append(int(match.group(1)))
    next_index = max(existing_indices, default=-1) + 1
    photo_paths = []
    for offset, face_crop in enumerate(face_crops):
        filepath = os.path.join(person_folder, f"{person_name}_{next_index + offset}.jpg")
        if not cv2.imwrite(filepath, face_crop):
            print(f"❌ Could not save face photo: {filepath}")
            return False
        photo_paths.append(filepath)

    print(f"🎉 Added {len(photo_paths)} gallery face photo(s) for '{person_name}'.")
    try:
        write_to_excel(person_name, photo_paths)
    except Exception as error:
        print(f"⚠️ Face photos were saved, but the Excel backup could not be updated: {error}")
    train_success, train_msg = train_model()
    print(f"🚀 Model training result: {train_msg}")
    return train_success

def replace_gallery_faces(person_name, image_paths):
    """Replace only a student's saved face photos and retrain the recognizer."""
    person_name = person_name.strip()
    if not is_safe_person_name(person_name):
        print("❌ Error: Invalid student name.")
        return False
    if not image_paths or len(image_paths) > 5:
        print("❌ Error: Choose between 1 and 5 gallery photos.")
        return False

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, photo_path FROM employees WHERE name = %s",
            (person_name,)
        )
        student = cursor.fetchone()
    finally:
        conn.close()
    if student is None:
        print("❌ Error: Student is not registered.")
        return False

    employee_id, previous_path = student
    person_folder = os.path.join(FACES_DIR, person_name)
    face_cascade = cv2.CascadeClassifier(HAAR_SAFE_PATH)
    if face_cascade.empty():
        print(f"❌ Error: Failed to load Haar Cascade from {HAAR_SAFE_PATH}")
        return False

    face_crops = []
    for image_path in image_paths:
        image = cv2.imread(image_path, cv2.IMREAD_COLOR)
        if image is None:
            print("❌ Error: A selected gallery photo could not be opened.")
            return False
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(
            gray, scaleFactor=1.2, minNeighbors=5, minSize=(80, 80)
        )
        if len(faces) != 1:
            print("❌ Each gallery photo must show exactly one clear face.")
            return False
        x, y, width, height = faces[0]
        face_crops.append(cv2.resize(gray[y:y + height, x:x + width], (200, 200)))

    parent_folder = os.path.dirname(person_folder)
    os.makedirs(parent_folder, exist_ok=True)
    staging_folder = tempfile.mkdtemp(prefix=f".{person_name}_replacement_", dir=parent_folder)
    staged_paths = []
    try:
        for index, face_crop in enumerate(face_crops):
            staged_path = os.path.join(staging_folder, f"{person_name}_{index}.jpg")
            if not cv2.imwrite(staged_path, face_crop):
                raise OSError(f"Could not save replacement face photo: {staged_path}")
            staged_paths.append(staged_path)
    except OSError as error:
        shutil.rmtree(staging_folder, ignore_errors=True)
        print(f"❌ {error}")
        return False

    backup_folder = None
    backup_moved = False
    replacement_installed = False
    try:
        if os.path.isdir(person_folder):
            backup_folder = tempfile.mkdtemp(prefix=f".{person_name}_backup_", dir=parent_folder)
            os.rmdir(backup_folder)
            os.replace(person_folder, backup_folder)
            backup_moved = True
        os.replace(staging_folder, person_folder)
        replacement_installed = True
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE employees SET photo_path = %s WHERE id = %s",
                (person_folder, employee_id)
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Student photo record was not updated.")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        train_success, train_msg = train_model()
        print(f"🚀 Model training result: {train_msg}")
        if not train_success:
            raise RuntimeError(train_msg)
    except Exception as error:
        app_logger = logging.getLogger(__name__)
        app_logger.exception("Could not replace face photos for %s", person_name)
        if replacement_installed and os.path.isdir(person_folder):
            try:
                shutil.rmtree(person_folder)
            except OSError:
                app_logger.exception("Could not remove the incomplete replacement folder for %s", person_name)
                return False
        if backup_moved and backup_folder and os.path.isdir(backup_folder):
            os.replace(backup_folder, person_folder)
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE employees SET photo_path = %s WHERE id = %s",
                (previous_path, employee_id)
            )
            conn.commit()
        except Exception:
            conn.rollback()
            app_logger.exception("Could not restore the previous photo path for %s", person_name)
        finally:
            conn.close()
        try:
            train_model()
        except Exception:
            app_logger.exception("Could not rebuild the previous model after photo replacement failed")
        if os.path.isdir(staging_folder):
            try:
                shutil.rmtree(staging_folder)
            except OSError:
                app_logger.exception("Could not remove temporary replacement folder %s", staging_folder)
        print(f"❌ Replacement was not completed: {error}")
        return False

    if backup_folder and os.path.isdir(backup_folder):
        try:
            shutil.rmtree(backup_folder)
        except OSError:
            logging.getLogger(__name__).exception(
                "New face photos are active, but the previous-photo backup could not be removed: %s",
                backup_folder
            )
    try:
        write_to_excel(person_name, [os.path.join(person_folder, os.path.basename(path)) for path in staged_paths])
    except Exception as error:
        print(f"⚠️ New face photos are active, but the Excel backup could not be updated: {error}")
    print(f"✅ Replaced face photos for '{person_name}'. Student details were not changed.")
    return True

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("❌ Usage: python recognition.py <person_name>")
    else:
        name = sys.argv[1]
        try:
            section = int(sys.argv[2]) if len(sys.argv) > 2 else 1
        except ValueError:
            print("❌ Usage: python recognition.py <person_name> [section 1|2|3]")
            sys.exit(2)
        roll_no = sys.argv[3] if len(sys.argv) > 3 else None
        cnic = None
        image_paths = []
        operation = "register"
        if not sys.stdin.isatty():
            try:
                registration_data = json.loads(sys.stdin.readline() or "{}")
            except json.JSONDecodeError as error:
                print(f"❌ Invalid registration data: {error}")
                sys.exit(2)
            cnic = registration_data.get("cnic")
            image_paths = registration_data.get("image_paths", [])
            operation = registration_data.get("operation", "register")
            if not isinstance(image_paths, list) or any(not isinstance(path, str) for path in image_paths):
                print("❌ Invalid gallery photo data.")
                sys.exit(2)
        if roll_no is not None and not re.fullmatch(r"[A-Za-z0-9/-]{1,30}", roll_no):
            print("❌ Error: Enter a valid roll number.")
            sys.exit(2)
        if cnic is not None and not re.fullmatch(r"\d{13}", cnic):
            print("❌ Error: CNIC must contain exactly 13 digits.")
            sys.exit(2)
        if operation == "append_gallery":
            registered = append_gallery_faces(name, image_paths)
        elif operation == "replace_gallery":
            registered = replace_gallery_faces(name, image_paths)
        elif operation == "register" and image_paths:
            registered = register_gallery_faces(
                name, image_paths, section=section, roll_no=roll_no, cnic=cnic
            )
        elif operation == "register":
            registered = capture_faces_and_train(name, section=section, roll_no=roll_no, cnic=cnic)
        else:
            print("❌ Invalid registration operation.")
            sys.exit(2)
        if not registered:
            print("STUDENT_SAVED: no")
            sys.exit(1)
