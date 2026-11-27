"""Database utility functions for Face Recognition Attendance System.
Seamlessly supports both MySQL (when running) and local SQLite (as fallback)
so the system never fails or throws connection errors when MySQL is offline.
"""
import os
import logging
import sqlite3
from datetime import datetime

DB_CONFIG = {
    "host": "localhost",
    "user": "root",
    "password": "",
    "database": "github_web_db",
    "connect_timeout": 1
}

SQLITE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "local_attendance.db")

class SQLiteCursorWrapper:
    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, sql, params=None):
        # Translate MySQL syntax to SQLite
        sql = sql.replace("%s", "?")
        sql = sql.replace("CURDATE()", "date('now', 'localtime')")
        sql = sql.replace("NOW()", "datetime('now', 'localtime')")
        if params is not None:
            return self.cursor.execute(sql, params)
        return self.cursor.execute(sql)

    def executemany(self, sql, seq_of_params):
        sql = sql.replace("%s", "?")
        sql = sql.replace("CURDATE()", "date('now', 'localtime')")
        sql = sql.replace("NOW()", "datetime('now', 'localtime')")
        return self.cursor.executemany(sql, seq_of_params)

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()

    def fetchmany(self, size=None):
        return self.cursor.fetchmany(size) if size else self.cursor.fetchmany()

    @property
    def lastrowid(self):
        return self.cursor.lastrowid

    @property
    def rowcount(self):
        return self.cursor.rowcount

    def close(self):
        try:
            self.cursor.close()
        except Exception:
            pass

class SQLiteConnectionWrapper:
    def __init__(self, conn):
        self.conn = conn

    def cursor(self):
        return SQLiteCursorWrapper(self.conn.cursor())

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def begin_immediate(self):
        self.conn.execute("BEGIN IMMEDIATE")

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

def init_sqlite_db():
    """Create the local SQLite tables used when MySQL is unavailable."""
    conn = sqlite3.connect(SQLITE_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS employees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            photo_path TEXT,
            section INTEGER NOT NULL DEFAULT 1,
            roll_no TEXT UNIQUE,
            cnic TEXT UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    employee_columns = {row[1] for row in cursor.execute("PRAGMA table_info(employees)")}
    if "section" not in employee_columns:
        cursor.execute("ALTER TABLE employees ADD COLUMN section INTEGER NOT NULL DEFAULT 1")
    if "roll_no" not in employee_columns:
        cursor.execute("ALTER TABLE employees ADD COLUMN roll_no TEXT")
    if "cnic" not in employee_columns:
        cursor.execute("ALTER TABLE employees ADD COLUMN cnic TEXT")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_employees_roll_no ON employees(roll_no)")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_employees_cnic ON employees(cnic)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_id INTEGER NOT NULL,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'IN',
            section INTEGER NOT NULL DEFAULT 1,
            session_id INTEGER,
            FOREIGN KEY (employee_id) REFERENCES employees(id)
        )
    """)
    attendance_columns = {row[1] for row in cursor.execute("PRAGMA table_info(attendance)")}
    if "section" not in attendance_columns:
        cursor.execute("ALTER TABLE attendance ADD COLUMN section INTEGER NOT NULL DEFAULT 1")
    if "session_id" not in attendance_columns:
        cursor.execute("ALTER TABLE attendance ADD COLUMN session_id INTEGER")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL COLLATE NOCASE UNIQUE,
            created_by INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    subject_columns = {row[1] for row in cursor.execute("PRAGMA table_info(subjects)")}
    if "created_by" not in subject_columns:
        cursor.execute("ALTER TABLE subjects ADD COLUMN created_by INTEGER")
    cursor.execute("INSERT OR IGNORE INTO subjects (name) VALUES ('General')")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS attendance_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            section INTEGER NOT NULL,
            attendance_date DATE NOT NULL,
            subject TEXT NOT NULL DEFAULT 'General' COLLATE NOCASE,
            status TEXT NOT NULL DEFAULT 'OPEN',
            teacher_id INTEGER,
            started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP,
            UNIQUE(section, attendance_date, subject)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS attendance_session_students (
            session_id INTEGER NOT NULL,
            employee_id INTEGER NOT NULL,
            PRIMARY KEY(session_id, employee_id),
            FOREIGN KEY (session_id) REFERENCES attendance_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
        )
    """)
    session_columns = {row[1] for row in cursor.execute("PRAGMA table_info(attendance_sessions)")}
    if "subject" not in session_columns:
        cursor.execute("PRAGMA foreign_keys = OFF")
        cursor.execute("""
            CREATE TABLE attendance_sessions_subject_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                section INTEGER NOT NULL,
                attendance_date DATE NOT NULL,
                subject TEXT NOT NULL DEFAULT 'General' COLLATE NOCASE,
                status TEXT NOT NULL DEFAULT 'OPEN',
                teacher_id INTEGER,
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP,
                UNIQUE(section, attendance_date, subject)
            )
        """)
        cursor.execute("""
            INSERT INTO attendance_sessions_subject_new
                (id, section, attendance_date, subject, status, teacher_id, started_at, completed_at)
            SELECT id, section, attendance_date, 'General', status, teacher_id, started_at, completed_at
            FROM attendance_sessions
        """)
        cursor.execute("""
            CREATE TABLE attendance_session_students_subject_new (
                session_id INTEGER NOT NULL,
                employee_id INTEGER NOT NULL,
                PRIMARY KEY(session_id, employee_id),
                FOREIGN KEY (session_id) REFERENCES attendance_sessions_subject_new(id) ON DELETE CASCADE,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            INSERT INTO attendance_session_students_subject_new (session_id, employee_id)
            SELECT session_id, employee_id FROM attendance_session_students
        """)
        cursor.execute("DROP TABLE attendance_session_students")
        cursor.execute("DROP TABLE attendance_sessions")
        cursor.execute("ALTER TABLE attendance_sessions_subject_new RENAME TO attendance_sessions")
        cursor.execute(
            "ALTER TABLE attendance_session_students_subject_new RENAME TO attendance_session_students"
        )
        cursor.execute("PRAGMA foreign_keys = ON")
    attendance_columns = {row[1] for row in cursor.execute("PRAGMA table_info(attendance)")}
    if "subject" not in attendance_columns:
        cursor.execute("ALTER TABLE attendance ADD COLUMN subject TEXT NOT NULL DEFAULT 'General'")
    cursor.execute("""
        UPDATE attendance
        SET subject = (
            SELECT attendance_sessions.subject
            FROM attendance_sessions
            WHERE attendance_sessions.id = attendance.session_id
        )
        WHERE session_id IS NOT NULL
          AND EXISTS (
              SELECT 1 FROM attendance_sessions
              WHERE attendance_sessions.id = attendance.session_id
          )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS faces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_id INTEGER NOT NULL,
            encoding TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
        )
    """)
    conn.commit()
    conn.close()

# Keep track of active DB mode
_ACTIVE_DB_TYPE = None
_MYSQL_FALLBACK_REPORTED = False

def get_db_connection():
    """Attempts MySQL connection; gracefully falls back to local SQLite if unavailable."""
    global _ACTIVE_DB_TYPE, _MYSQL_FALLBACK_REPORTED
    try:
        import mysql.connector
        conn = mysql.connector.connect(**DB_CONFIG)
    except Exception as e:
        # Graceful SQLite fallback
        init_sqlite_db()
        raw_conn = sqlite3.connect(SQLITE_PATH, timeout=10.0)
        _ACTIVE_DB_TYPE = "sqlite"
        if not _MYSQL_FALLBACK_REPORTED:
            logging.warning("MySQL is unavailable; attendance data is using the local SQLite database: %s", e)
            _MYSQL_FALLBACK_REPORTED = True
        return SQLiteConnectionWrapper(raw_conn)

    try:
        cursor = conn.cursor()
        employee_columns = {}
        cursor.execute("SHOW COLUMNS FROM employees")
        employee_columns.update({row[0] for row in cursor.fetchall()})
        if "section" not in employee_columns:
            cursor.execute("ALTER TABLE employees ADD COLUMN section INT NOT NULL DEFAULT 1")
        if "roll_no" not in employee_columns:
            cursor.execute("ALTER TABLE employees ADD COLUMN roll_no VARCHAR(30) NULL")
        if "cnic" not in employee_columns:
            cursor.execute("ALTER TABLE employees ADD COLUMN cnic CHAR(13) NULL")

        cursor.execute("SHOW INDEX FROM employees WHERE Key_name = 'uq_employees_roll_no'")
        if cursor.fetchone() is None:
            cursor.execute("CREATE UNIQUE INDEX uq_employees_roll_no ON employees(roll_no)")
        cursor.execute("SHOW INDEX FROM employees WHERE Key_name = 'uq_employees_cnic'")
        if cursor.fetchone() is None:
            cursor.execute("CREATE UNIQUE INDEX uq_employees_cnic ON employees(cnic)")

        attendance_columns = set()
        cursor.execute("SHOW COLUMNS FROM attendance")
        attendance_column_rows = cursor.fetchall()
        attendance_columns.update(row[0] for row in attendance_column_rows)
        if "section" not in attendance_columns:
            cursor.execute("ALTER TABLE attendance ADD COLUMN section INT NOT NULL DEFAULT 1")
        if "session_id" not in attendance_columns:
            cursor.execute("ALTER TABLE attendance ADD COLUMN session_id INT NULL")
        status_type = next(row[1].lower() for row in attendance_column_rows if row[0] == "status")
        if "absent" not in status_type:
            cursor.execute("ALTER TABLE attendance MODIFY COLUMN status ENUM('IN', 'OUT', 'ABSENT') NOT NULL DEFAULT 'IN'")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS subjects (
                id INT AUTO_INCREMENT PRIMARY KEY,
                name VARCHAR(100) NOT NULL UNIQUE,
                created_by INT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("SHOW COLUMNS FROM subjects")
        subject_columns = {row[0] for row in cursor.fetchall()}
        if "created_by" not in subject_columns:
            cursor.execute("ALTER TABLE subjects ADD COLUMN created_by INT NULL")
        cursor.execute("INSERT IGNORE INTO subjects (name) VALUES ('General')")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS attendance_sessions (
                id INT AUTO_INCREMENT PRIMARY KEY,
                section INT NOT NULL,
                attendance_date DATE NOT NULL,
                subject VARCHAR(100) NOT NULL DEFAULT 'General',
                status VARCHAR(16) NOT NULL DEFAULT 'OPEN',
                teacher_id INT NULL,
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP NULL,
                UNIQUE KEY uq_attendance_session_section_date_subject (section, attendance_date, subject)
            )
        """)
        cursor.execute("SHOW COLUMNS FROM attendance_sessions")
        session_columns = {row[0] for row in cursor.fetchall()}
        if "subject" not in session_columns:
            cursor.execute(
                "ALTER TABLE attendance_sessions ADD COLUMN subject VARCHAR(100) NOT NULL DEFAULT 'General'"
            )
        cursor.execute("SHOW INDEX FROM attendance_sessions")
        session_indexes = {}
        for index_row in cursor.fetchall():
            session_indexes.setdefault(index_row[2], []).append((index_row[3], index_row[4]))
        for index_name, index_columns in session_indexes.items():
            ordered_columns = [column for _, column in sorted(index_columns)]
            if ordered_columns == ["section", "attendance_date"]:
                cursor.execute(f"ALTER TABLE attendance_sessions DROP INDEX `{index_name}`")
        cursor.execute("SHOW INDEX FROM attendance_sessions")
        session_indexes = {}
        for index_row in cursor.fetchall():
            session_indexes.setdefault(index_row[2], []).append((index_row[3], index_row[4]))
        subject_index_exists = any(
            [column for _, column in sorted(index_columns)] == ["section", "attendance_date", "subject"]
            for index_columns in session_indexes.values()
        )
        if not subject_index_exists:
            cursor.execute("""
                CREATE UNIQUE INDEX uq_attendance_session_section_date_subject
                ON attendance_sessions(section, attendance_date, subject)
            """)
        if "subject" not in attendance_columns:
            cursor.execute("ALTER TABLE attendance ADD COLUMN subject VARCHAR(100) NOT NULL DEFAULT 'General'")
        cursor.execute("""
            UPDATE attendance a
            JOIN attendance_sessions s ON s.id = a.session_id
            SET a.subject = s.subject
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS attendance_session_students (
                session_id INT NOT NULL,
                employee_id INT NOT NULL,
                PRIMARY KEY(session_id, employee_id),
                FOREIGN KEY (session_id) REFERENCES attendance_sessions(id) ON DELETE CASCADE,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            )
        """)
        conn.commit()
        cursor.close()
    except Exception:
        conn.close()
        raise

    _ACTIVE_DB_TYPE = "mysql"
    return conn

def record_attendance_once(employee_id, section=None, session_id=None):
    """Record one present check-in per student on the selected session date."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        if isinstance(conn, SQLiteConnectionWrapper):
            conn.begin_immediate()
            cursor.execute("SELECT section FROM employees WHERE id = %s", (employee_id,))
        else:
            cursor.execute("SELECT section FROM employees WHERE id = %s FOR UPDATE", (employee_id,))
        employee = cursor.fetchone()
        if employee is None:
            conn.rollback()
            return False
        employee_section = employee[0]
        if section is not None and employee_section != section:
            conn.rollback()
            return False
        attendance_section = employee_section if section is None else section
        attendance_date = datetime.now().date().isoformat()
        attendance_subject = "General"

        if session_id is not None:
            if isinstance(conn, SQLiteConnectionWrapper):
                cursor.execute(
                    "SELECT section, status, attendance_date, subject FROM attendance_sessions WHERE id = %s",
                    (session_id,)
                )
            else:
                cursor.execute(
                    "SELECT section, status, attendance_date, subject FROM attendance_sessions WHERE id = %s FOR UPDATE",
                    (session_id,)
                )
            active_session = cursor.fetchone()
            if active_session is None or active_session[0:2] != (attendance_section, "OPEN"):
                conn.rollback()
                return False
            attendance_date = str(active_session[2])
            attendance_subject = active_session[3]

        cursor.execute(
            "SELECT id FROM attendance WHERE employee_id = %s AND DATE(timestamp) = %s AND subject = %s AND status IN ('IN', 'Present')",
            (employee_id, attendance_date, attendance_subject)
        )
        if cursor.fetchone() is not None:
            conn.rollback()
            return False

        cursor.execute(
            "INSERT INTO attendance (employee_id, timestamp, status, section, session_id, subject) VALUES (%s, %s, 'IN', %s, %s, %s)",
            (
                employee_id,
                f"{attendance_date} {datetime.now().strftime('%H:%M:%S')}",
                attendance_section,
                session_id,
                attendance_subject
            )
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def get_db_status():
    """Returns status information about the active database backend."""
    global _ACTIVE_DB_TYPE
    if _ACTIVE_DB_TYPE is None:
        conn = get_db_connection()
        conn.close()
    return {
        "type": _ACTIVE_DB_TYPE or "sqlite",
        "is_mysql": _ACTIVE_DB_TYPE == "mysql",
        "label": "Online Database" if _ACTIVE_DB_TYPE == "mysql" else "Local Database"
    }

def is_person_in_db(name):
    """Checks whether an employee with the given name exists in the database."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM employees WHERE name = %s", (name.strip(),))
        result = cursor.fetchone()[0]
        conn.close()
        return result > 0
    except Exception:
        logging.exception("Could not check whether the student is already registered")
        raise