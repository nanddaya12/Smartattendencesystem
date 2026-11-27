import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
import os
import json
import re
import shutil
import subprocess
import webbrowser
import tkinter as tk
from tkinter import messagebox, filedialog, ttk
from datetime import datetime
import openpyxl
from tkcalendar import DateEntry
from common_paths import APP_PORT, FACES_DIR, EXCEL_PATH, HAAR_ORIGINAL_PATH, HAAR_SAFE_PATH
from db_utils import is_person_in_db, get_db_connection
from train import train_model

# Ensure folders and Haar Cascade file exist
os.makedirs(FACES_DIR, exist_ok=True)
os.makedirs(os.path.dirname(EXCEL_PATH), exist_ok=True)
if not os.path.exists(HAAR_SAFE_PATH):
    if os.path.exists(HAAR_ORIGINAL_PATH):
        shutil.copyfile(HAAR_ORIGINAL_PATH, HAAR_SAFE_PATH)

root = tk.Tk()
APP_DIR = os.path.dirname(os.path.abspath(__file__))
root.title("Smart Attendance System")
root.geometry("620x720")
root.configure(bg="#f8fafc")

header_frame = tk.Frame(root, bg="#1e293b", pady=12)
header_frame.pack(fill="x")

title_label = tk.Label(header_frame, text="Smart Attendance System", font=("Arial", 16, "bold"), fg="#ffffff", bg="#1e293b")
title_label.pack()

total_users_label = tk.Label(root, text="Loading users...", font=("Arial", 10, "bold"), bg="#f8fafc", fg="#475569")
total_users_label.pack(pady=6)

# Enrollment Section
enroll_frame = tk.LabelFrame(root, text=" Add Employee ", font=("Arial", 11, "bold"), bg="#f8fafc", padx=10, pady=10)
enroll_frame.pack(fill="x", padx=20, pady=5)

name_label = tk.Label(enroll_frame, text="Employee Name:", font=("Arial", 10), bg="#f8fafc")
name_label.pack(anchor="w")
name_entry = tk.Entry(enroll_frame, width=35, font=("Arial", 11))
name_entry.pack(fill="x", pady=4)
tk.Label(enroll_frame, text="Section:", font=("Arial", 10), bg="#f8fafc").pack(anchor="w")
section_var = tk.StringVar(value="1")
ttk.Combobox(enroll_frame, textvariable=section_var, values=("1", "2", "3"), state="readonly").pack(fill="x", pady=4)
tk.Label(enroll_frame, text="Roll Number:", font=("Arial", 10), bg="#f8fafc").pack(anchor="w")
roll_entry = tk.Entry(enroll_frame, width=35, font=("Arial", 11))
roll_entry.pack(fill="x", pady=4)
tk.Label(enroll_frame, text="CNIC (13 digits):", font=("Arial", 10), bg="#f8fafc").pack(anchor="w")
cnic_entry = tk.Entry(enroll_frame, width=35, font=("Arial", 11))
cnic_entry.pack(fill="x", pady=4)

def add_person():
    name = name_entry.get().strip()
    roll_no = roll_entry.get().strip().upper()
    cnic = re.sub(r"[-\s]", "", cnic_entry.get())
    if not name:
        messagebox.showwarning("Missing Name", "Please enter the employee's name.")
        return
    if not re.fullmatch(r"[A-Z0-9/-]{1,30}", roll_no):
        messagebox.showwarning("Invalid Roll Number", "Enter a roll number using up to 30 letters, numbers, dashes, or slashes.")
        return
    if not re.fullmatch(r"\d{13}", cnic):
        messagebox.showwarning("Invalid CNIC", "Enter the student's 13-digit CNIC, with or without dashes.")
        return
    if is_person_in_db(name):
        messagebox.showinfo("Already Added", f"'{name}' is already in the employee list.")
        return
    try:
        # Runs real-time face capture & automatic training
        section = section_var.get()
        result = subprocess.run(
            [sys.executable, os.path.join(APP_DIR, "recognition.py"), name, section, roll_no],
            input=json.dumps({"cnic": cnic}),
            text=True,
            cwd=APP_DIR,
            check=False
        )
        if result.returncode == 0:
            messagebox.showinfo("Success", f"Face photos saved and recognition data updated for '{name}' in Section {section}.")
            name_entry.delete(0, tk.END)
            roll_entry.delete(0, tk.END)
            cnic_entry.delete(0, tk.END)
            refresh_user_list()
        else:
            messagebox.showwarning("Notice", "Face capture was cancelled or finished with a warning.")
    except Exception as e:
        messagebox.showerror("Error", f"Could not add employee:\n{e}")

def retrain_model_gui():
    try:
        success, msg = train_model()
        if success:
            messagebox.showinfo("Success", f"AI Model retrained successfully:\n{msg}")
        else:
            messagebox.showwarning("Notice", msg)
    except Exception as e:
        messagebox.showerror("Error", f"Training error:\n{e}")

def start_recognition():
    try:
        if not webbrowser.open(f"http://127.0.0.1:{APP_PORT}/teacher-access"):
            raise RuntimeError("Could not open the teacher attendance page.")
        messagebox.showinfo("Teacher Attendance", "Choose a section in the teacher web app, then start and finish its camera session.")
    except Exception as e:
        messagebox.showerror("Error", f"Recognition could not start:\n{e}")

def delete_user_by_name(name):
    messagebox.showinfo(
        "Student details are locked",
        f"'{name}' is saved. Only their face photos can be replaced from the teacher dashboard."
    )

def export_to_excel():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT e.name, a.section, a.subject, a.timestamp, a.status
            FROM attendance a
            JOIN employees e ON a.employee_id = e.id
            ORDER BY DATE(a.timestamp) DESC, a.section ASC, a.timestamp ASC
        """)
        records = cursor.fetchall()
        conn.close()

        if not records:
            messagebox.showinfo("Notice", "No attendance records found to export.")
            return

        filepath = filedialog.asksaveasfilename(defaultextension=".xlsx", filetypes=[("Excel files", "*.xlsx")])
        if not filepath:
            return

        wb = openpyxl.Workbook()
        sheet = wb.active
        sheet.append(["Name", "Section", "Subject", "Timestamp", "Status"])
        for name, section, subject, ts, status in records:
            sheet.append([name, section, subject, ts.strftime('%Y-%m-%d %H:%M:%S') if hasattr(ts, "strftime") else str(ts or ""), status or 'IN'])
        wb.save(filepath)
        messagebox.showinfo("Export Complete", f"Attendance successfully exported to:\n{filepath}")
    except Exception as e:
        messagebox.showerror("Error", f"Export failed:\n{e}")

def show_attendance(name):
    try:
        conn = get_db_connection()
        cursor = conn.cursor(buffered=True)
        cursor.execute("SELECT id FROM employees WHERE name = %s", (name,))
        ids = [row[0] for row in cursor.fetchall()]
        if not ids:
            messagebox.showinfo("Not Found", f"No records found for '{name}'.")
            return
        attendance_records = []
        for emp_id in ids:
            cursor.execute("""
                SELECT timestamp, section, subject, status FROM attendance
                WHERE employee_id = %s
                ORDER BY timestamp DESC
            """, (emp_id,))
            attendance_records.extend(cursor.fetchall())
        conn.close()

        win = tk.Toplevel(root)
        win.title(f"{name} - Attendance")
        win.geometry("420x420")
        win.configure(bg="#f8fafc")

        tk.Label(win, text=f"{name} — Attendance History", font=("Arial", 12, "bold"), bg="#f8fafc").pack(pady=8)
        listbox = tk.Listbox(win, width=48, height=14, font=("Consolas", 10))
        listbox.pack(padx=10, pady=5)

        if attendance_records:
            for record in sorted(attendance_records, reverse=True):
                timestamp = record[0].strftime('%Y-%m-%d %H:%M:%S') if hasattr(record[0], "strftime") else str(record[0])
                listbox.insert(tk.END, f"{timestamp} — {record[2]} — Section {record[1]} — {record[3]}")
        else:
            listbox.insert(tk.END, "No attendance records found.")

        def filter_by_date():
            top = tk.Toplevel(win)
            top.title("Choose Date")
            top.geometry("300x150")

            tk.Label(top, text="Select Date:").pack(pady=5)
            cal = DateEntry(top, width=12, background='darkblue', foreground='white', borderwidth=2, year=datetime.now().year)
            cal.pack(pady=5)

            def apply_filter():
                date_str = cal.get_date().strftime('%Y-%m-%d')
                filtered = [
                    ts for ts in attendance_records
                    if (ts[0].strftime('%Y-%m-%d') if hasattr(ts[0], "strftime") else str(ts[0])[:10]) == date_str
                ]
                listbox.delete(0, tk.END)
                if filtered:
                    for ts in filtered:
                        timestamp = ts[0].strftime('%Y-%m-%d %H:%M:%S') if hasattr(ts[0], "strftime") else str(ts[0])
                        listbox.insert(tk.END, f"{timestamp} — {ts[2]} — Section {ts[1]} — {ts[3]}")
                else:
                    listbox.insert(tk.END, f"No records on {date_str}")

            tk.Button(top, text="Apply Filter", command=apply_filter).pack(pady=8)

        tk.Button(win, text="📅 Filter by Date", command=filter_by_date, bg="#e2e8f0").pack(pady=6)

    except Exception as e:
        messagebox.showerror("Error", f"Error loading attendance:\n{e}")

def refresh_user_list():
    for widget in user_frame.winfo_children():
        widget.destroy()
    try:
        conn = get_db_connection()
        cursor = conn.cursor(buffered=True)
        cursor.execute("SELECT DISTINCT name, section FROM employees ORDER BY section ASC, name ASC")
        users = cursor.fetchall()
        cursor.execute("SELECT COUNT(DISTINCT name) FROM employees")
        total = cursor.fetchone()[0]
        conn.close()
        total_users_label.config(text=f"👥 Employees: {total}")

        if not users:
            tk.Label(user_frame, text="No employees added yet.", bg="#ffffff", fg="#94a3b8").pack(pady=10)

        for name, section in users:
            row = tk.Frame(user_frame, bg="#ffffff", pady=4)
            row.pack(fill="x", pady=2, padx=10)
            tk.Label(row, text=f"{name} — Section {section}", width=30, anchor="w", font=("Arial", 10, "bold"), bg="#ffffff").pack(side="left")
            tk.Label(row, text="Details locked", bg="#ffffff", fg="#64748b", font=("Arial", 9)).pack(side="right", padx=6)
            tk.Button(row, text="Logs", bg="#3b82f6", fg="white", font=("Arial", 9), command=lambda n=name: show_attendance(n)).pack(side="right", padx=2)
    except Exception as e:
        messagebox.showerror("Database Error", f"Could not load users:\n{e}")

# Action Buttons
btn_frame = tk.Frame(root, bg="#f8fafc")
btn_frame.pack(fill="x", padx=20, pady=5)

tk.Button(enroll_frame, text="📸 Capture Face and Save", command=add_person, bg="#2563eb", fg="white", font=("Arial", 10, "bold"), pady=4).pack(fill="x", pady=4)
tk.Button(btn_frame, text="🔍 Start Face Recognition", command=start_recognition, bg="#10b981", fg="white", font=("Arial", 11, "bold"), pady=6).pack(fill="x", pady=3)
tk.Button(btn_frame, text="🧠 Update Face Data", command=retrain_model_gui, bg="#64748b", fg="white", font=("Arial", 10), pady=4).pack(fill="x", pady=3)
tk.Button(btn_frame, text="📤 Export Attendance to Excel", command=export_to_excel, bg="#0284c7", fg="white", font=("Arial", 10), pady=4).pack(fill="x", pady=3)

# Directory Frame
tk.Label(root, text="📋 Employee List", font=("Arial", 11, "bold"), bg="#f8fafc", fg="#334155").pack(pady=4)
user_frame = tk.Frame(root, bg="#ffffff", relief="groove", bd=1)
user_frame.pack(fill="both", expand=True, padx=20, pady=5)

refresh_user_list()

root.mainloop()
