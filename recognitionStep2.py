import sys
import webbrowser
from common_paths import APP_PORT


def run_recognition():
    """Open the teacher page for section-based attendance and absence finalization."""
    attendance_url = f"http://127.0.0.1:{APP_PORT}/teacher-access"
    if webbrowser.open(attendance_url):
        print(f"Opened {attendance_url}")
        print("Choose a section, start its camera, and finish the session to save absences.")
        return True
    print(f"Could not open {attendance_url}. Start the Flask app first.")
    return False


if __name__ == "__main__":
    sys.exit(0 if run_recognition() else 1)
