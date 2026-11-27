# Smart Attendance System

A local teacher app for registering students, capturing face photos, recording daily attendance, and exporting attendance records. The web app uses Flask, OpenCV LBPH, and a local SQLite database by default, with MySQL support when available.

This standalone USB copy of the project and its student data is stored in `E:\SmartAttendanceSystem`. Captured student photos are under `E:\SmartAttendanceSystem\data\faces_temp`, and the local database is `E:\SmartAttendanceSystem\local_attendance.db`.

## Run on Windows

1. Keep the USB plugged in and assigned drive letter `E:`, install Python 3.10 or newer, and connect a working laptop webcam.
2. Double-click `setup_windows.bat` for the one-time setup. It creates an isolated `.venv` for this project, installs and checks the requirements, creates a Desktop shortcut and a Windows sign-in shortcut, and starts the app. You need an internet connection for the initial Python package download.
3. After setup, double-click the **Smart Attendance System** Desktop icon or sign in to Windows to start the USB app automatically. VS Code and the agent are not needed.

Alternatively, open PowerShell in this project folder and install the packages:

   ```powershell
   python -m pip install -r requirements.txt
   ```

Alternatively, double-click `start_app.bat`. It uses `.venv` after setup, automatically opens the browser, and retries if the server stops. Keep its command window open. The USB app uses `http://127.0.0.1:5001/teacher-access` so it does not accidentally open a different project copy using port 5000. The Windows Startup shortcut runs after you sign in; the USB must be connected and mounted as `E:`. Remove **Smart Attendance System** from the Windows Startup folder to disable automatic startup.

The app is laptop-only: it listens on `127.0.0.1` and does not require HTTPS, certificates, Wi-Fi setup, or firewall changes. The laptop webcam is used for enrollment and live attendance scanning. Automatic start occurs after Windows sign-in, not before login; the app is available while the laptop is awake and the USB remains connected. Sleep or shutdown pauses it.

Run the isolated regression tests with:

```powershell
python -m unittest discover -s tests -v
```

After installing the application environment, run the tests using `.venv\Scripts\python.exe -m unittest discover -s tests -v`. The tests use a temporary SQLite database and synthetic images, not the saved attendance records.

Your existing teacher account is in the D: database. If the sign-in page asks you to create an account instead, stop and check the database before registering again.

The app binds only to the laptop itself, so other devices cannot connect to it. The generated teacher session key and local attendance database are private local files and are excluded from Git.

Student login is available at `/student-access`. Students can sign in with their registered face using the laptop camera, or continue to use the existing roll-number-and-CNIC login. Teachers must register the student and capture face photos before face login can work. Face login compares three camera frames against the trained local model and requires at least two matches. Camera frames are processed in memory and are not saved by the login route. If the camera or model is unavailable, students can use roll number and CNIC instead. CNIC is used only to verify the existing login and is never shown on the student attendance page.

## Use the app

1. Teachers sign in or create a teacher account. The dashboard opens with separate **Take Attendance**, **Register Student**, and **View Attendance** pages; choose a task to open only that page. The app title returns to the dashboard. Students can use **Student attendance login** with their registered roll number and CNIC to view only their own attendance history.
2. Register each student with their name, unique roll number, 13-digit CNIC, and Section 1, 2, or 3. Capture face samples using the laptop webcam or choose 1–5 clear JPG, PNG, or WebP photos from the laptop. Each photo should show one face. CNIC is kept private and is not shown in the student list or attendance export.
3. A teacher can take attendance only for subjects they own: subjects they created or unassigned legacy subjects they explicitly claim because they teach them. Subjects they do not own are hidden, and the server enforces ownership when starting, scanning, finishing, or retaking attendance. Choose today or a past date and select a section. Future dates are not allowed.
4. Start an attendance session and keep the **Laptop webcam face scanner** open. The scanner continuously recognizes faces in the selected section and marks matched students Present. When everyone has been checked, click **Finish Attendance** to mark remaining students Absent.
5. Attendance records are saved with their date, subject, section, and session in the local database. Changing the selected date does not erase past records. Retaking a completed session keeps its prior absence entries as **Previously absent (retaken)** history and saves a new final result. Student profiles with attendance history cannot be deleted from the dashboard.
6. Select a subject and date to review its section lists, or use `/export_csv` to download attendance records, including retained retake history, with section, subject, and status. Back up `local_attendance.db` regularly to preserve the records.

If a student is not recognised, use **Replace face photos** in the student list to select up to five clearer gallery samples, then retake that section's attendance. A retake keeps existing Present check-ins and recalculates absences when you finish. The camera shows its match distance for unrecognised faces; a lower number is a closer match.

After registration, a student's name, roll number, CNIC, and section are locked. Teachers can replace only that student's saved face photos; the previous photos are kept as a rollback backup until the new recognition model trains successfully.

Student details and face photos are saved before the recognizer is retrained. If model training needs attention, the registration page confirms the student was saved and shows a separate model warning. If webcam capture or gallery validation fails before saving, the page reports the specific capture error and does not create a partial student record. For webcam registration, keep the laptop camera available and follow the capture prompt; for gallery registration, select 1–5 clear photos with exactly one visible face in each.

The optional Tkinter utility can be started with `python tkinterr.py`. It is a local-only utility and does not use the web teacher login. Use the teacher web dashboard for section attendance sessions and Present/Absent finalization.

## Database

When MySQL at `localhost:3306` is unavailable, student and attendance data use `local_attendance.db` in this folder. Teacher accounts always use this local SQLite database. Existing databases are upgraded automatically with section, roll number, CNIC, session, and subject fields; existing sessions and attendance are preserved under the General subject. Existing students without a section remain in Section 1. To use MySQL, create the schema in `schema.sql` and configure the connection in `db_utils.py`. Back up the SQLite file and student photo folders before moving or reinstalling the app.

## Recognition limitations

The recognizer uses LBPH with a fixed distance threshold and trains each saved face in both horizontal orientations to support gallery photos and mirrored webcam frames. Student face login requires the same match in at least two of three frames, but it is not a liveness check and can be fooled by a photo or screen. Retraining saves to a temporary model and only replaces the current model after training and saving succeed. There is no labelled test dataset, so the project has no measured accuracy rate. Lighting, camera quality, and face angle can affect matches. A face match can be wrong; review the attendance list before relying on it. Test locally with your students before using attendance records for important decisions.

## Requirements

See `requirements.txt`. `opencv-contrib-python` is required because it provides OpenCV's LBPH face recognizer.
# Smartattendencesystem  
