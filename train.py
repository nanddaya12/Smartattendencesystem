import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
import os
import json
import shutil
import tempfile
import cv2
import numpy as np
from PIL import Image
import mysql.connector
from common_paths import HAAR_ORIGINAL_PATH, HAAR_SAFE_PATH, TRAINER_PATH, LABELS_MAP_PATH
from db_utils import get_db_connection

def add_face_training_samples(face, employee_id, faces, ids):
    """Train on both orientations so gallery and mirrored webcam faces can match."""
    normalized_face = cv2.resize(face, (200, 200))
    faces.extend((normalized_face, cv2.flip(normalized_face, 1)))
    ids.extend((employee_id, employee_id))

def ensure_haar_cascade():
    """Ensure Haar Cascade XML is available in safe path."""
    if not os.path.exists(HAAR_SAFE_PATH):
        if os.path.exists(HAAR_ORIGINAL_PATH):
            shutil.copyfile(HAAR_ORIGINAL_PATH, HAAR_SAFE_PATH)
        else:
            raise FileNotFoundError(f"Haar Cascade XML not found at {HAAR_ORIGINAL_PATH}")
    
    cascade = cv2.CascadeClassifier(HAAR_SAFE_PATH)
    if cascade.empty():
        raise ValueError(f"Haar Cascade failed to load from {HAAR_SAFE_PATH}")
    return cascade

def train_model():
    """Rebuilds the LBPH model using the current face images stored in the database."""
    print("🧠 Starting face model training...")
    face_cascade = ensure_haar_cascade()

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM faces")
        cursor.execute("SELECT id, name, photo_path FROM employees WHERE photo_path IS NOT NULL")
        records = cursor.fetchall()
    except Exception as e:
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()
        print(f"❌ Database connection error: {e}")
        return False, f"Database connection error: {e}"

    faces, ids = [], []
    new_faces_count = 0
    temporary_model_path = None

    for emp_id, emp_name, photo_path in records:
        path = (photo_path or "").strip()
        if not os.path.exists(path):
            continue

        image_files = []
        if os.path.isdir(path):
            for root, _, files in os.walk(path):
                for f in sorted(files):
                    if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp")):
                        image_files.append(os.path.join(root, f))
        else:
            image_files.append(path)

        for img_path in image_files:
            try:
                img = Image.open(img_path).convert("L")
                img_np = np.array(img, "uint8")
                if img_np.shape[:2] == (200, 200):
                    detected_faces = [(0, 0, 200, 200)]
                else:
                    detected_faces = face_cascade.detectMultiScale(img_np, 1.1, 5)
                    if len(detected_faces) == 0:
                        detected_faces = face_cascade.detectMultiScale(img_np, 1.05, 3)

                if len(detected_faces) == 0:
                    print(f"⚠️ No face found in image: {img_path}")
                    continue

                for (x, y, w, h) in detected_faces:
                    face = cv2.resize(img_np[y:y+h, x:x+w], (200, 200))
                    add_face_training_samples(face, emp_id, faces, ids)
                    new_faces_count += 1

                    for training_face in (face, cv2.flip(face, 1)):
                        encoding = json.dumps(training_face.flatten().tolist())
                        cursor.execute(
                            "INSERT INTO faces (employee_id, encoding) VALUES (%s, %s)",
                            (emp_id, encoding)
                        )

            except Exception as e:
                print(f"❌ Error processing face image ({img_path}): {e}")

    try:
        if not faces:
            print("⚠️ No face images found to train model.")
            conn.rollback()
            return False, "No face images found to train."

        recognizer = cv2.face.LBPHFaceRecognizer_create()
        recognizer.train(faces, np.array(ids))
        print(
            f"🆕 Face model trained with {new_faces_count} source face sample(s) "
            f"({len(faces)} orientation-aware training samples)."
        )

        model_directory = os.path.dirname(TRAINER_PATH)
        os.makedirs(model_directory, exist_ok=True)
        model_descriptor, temporary_model_path = tempfile.mkstemp(
            prefix=".trainer_", suffix=".yml", dir=model_directory
        )
        os.close(model_descriptor)
        recognizer.save(temporary_model_path)
        conn.commit()
        os.replace(temporary_model_path, TRAINER_PATH)
        temporary_model_path = None
        print(f"✅ Model saved successfully at: {TRAINER_PATH}")
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
        conn.close()
        if temporary_model_path and os.path.exists(temporary_model_path):
            os.remove(temporary_model_path)

    # Update labels mapping file
    try:
        with open(LABELS_MAP_PATH, "w", encoding="utf-8") as f:
            for emp_id, emp_name, photo_path in records:
                f.write(f"{emp_id},{emp_name},{photo_path}\n")
    except Exception as e:
        print(f"⚠️ Warning updating labels map: {e}")

    return True, f"Model successfully trained with {new_faces_count} samples."

if __name__ == "__main__":
    success, msg = train_model()
    if success:
        print(f"🎉 Success: {msg}")
    else:
        print(f"❌ Notice: {msg}")
