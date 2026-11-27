-- Veritabanını oluştur
CREATE DATABASE IF NOT EXISTS github_web_db;
USE github_web_db;

-- 2. employees tablosu
CREATE TABLE IF NOT EXISTS employees (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    department VARCHAR(100),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    photo_path TEXT,
    section TINYINT NOT NULL DEFAULT 1,
    roll_no VARCHAR(30) UNIQUE,
    cnic CHAR(13) UNIQUE
);

CREATE TABLE IF NOT EXISTS subjects (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE,
    created_by INT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

INSERT IGNORE INTO subjects (name) VALUES ('General');

CREATE TABLE IF NOT EXISTS attendance_sessions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    section TINYINT NOT NULL,
    attendance_date DATE NOT NULL,
    subject VARCHAR(100) NOT NULL DEFAULT 'General',
    status VARCHAR(16) NOT NULL DEFAULT 'OPEN',
    teacher_id INT,
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP NULL,
    UNIQUE KEY uq_attendance_session_section_date_subject (section, attendance_date, subject)
);

CREATE TABLE IF NOT EXISTS attendance_session_students (
    session_id INT NOT NULL,
    employee_id INT NOT NULL,
    PRIMARY KEY (session_id, employee_id),
    FOREIGN KEY (session_id) REFERENCES attendance_sessions(id) ON DELETE CASCADE,
    FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
);

-- 3. attendance tablosu
CREATE TABLE IF NOT EXISTS attendance (
    id INT AUTO_INCREMENT PRIMARY KEY,
    employee_id INT NOT NULL,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status ENUM('IN', 'OUT', 'ABSENT') NOT NULL DEFAULT 'IN',
    section TINYINT NOT NULL DEFAULT 1,
    session_id INT,
    subject VARCHAR(100) NOT NULL DEFAULT 'General',
    FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
);

-- 4. faces tablosu
CREATE TABLE IF NOT EXISTS faces (
    id INT AUTO_INCREMENT PRIMARY KEY,
    employee_id INT NOT NULL,
    encoding LONGTEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
);
