import os
import unicodedata

APP_PORT = int(os.environ.get("SMART_ATTENDANCE_PORT", "5000"))

# Keep face data alongside the project so the complete app can live on D:.
APP_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(APP_FOLDER, exist_ok=True)

# Ortak yollar
FACES_DIR = os.path.join(APP_FOLDER, "faces_temp")
EXCEL_PATH = os.path.join(APP_FOLDER, "employees_temp.xlsx")
TRAINER_PATH = os.path.join(APP_FOLDER, "trainer_safe.yml")
HAAR_SAFE_PATH = os.path.join(APP_FOLDER, "haarcascade_safe.xml")
HAAR_ORIGINAL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "haarcascade_frontalface_default.xml")
LABELS_MAP_PATH = os.path.join(APP_FOLDER, "labels_map.txt")

def is_safe_person_name(name):
    """Return whether a student name is safe to use in a Windows folder path."""
    if not isinstance(name, str) or name != name.strip():
        return False
    if not name or len(name) > 100:
        return False
    allowed_punctuation = {" ", "_", ".", "'", "-"}
    if not all(unicodedata.category(char)[0] in {"L", "M", "N"} or char in allowed_punctuation for char in name):
        return False
    if unicodedata.category(name[0])[0] not in {"L", "N"}:
        return False
    if name.endswith((".", " ")):
        return False
    device_name = name.split(".", 1)[0].upper()
    return device_name not in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10))
    }
