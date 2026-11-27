import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
import os
import openpyxl
from common_paths import EXCEL_PATH
from db_utils import get_db_connection

def sync_excel_to_mysql():
    """Reads Excel employee records and ensures they exist in MySQL."""
    if not os.path.exists(EXCEL_PATH):
        print(f"❌ Excel file not found: {EXCEL_PATH}")
        return False

    try:
        wb = openpyxl.load_workbook(EXCEL_PATH)
        sheet = wb.active
    except Exception as e:
        print(f"❌ Failed to read Excel workbook: {e}")
        return False

    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        inserted_count = 0

        for row in sheet.iter_rows(min_row=2, values_only=True):
            if not row or len(row) < 2:
                continue
            name, photo_path = row[0], row[1]
            if name and photo_path:
                name = str(name).strip()
                photo_path = str(photo_path).strip()

                cursor.execute("SELECT COUNT(*) FROM employees WHERE name = %s AND photo_path = %s", (name, photo_path))
                if cursor.fetchone()[0] == 0:
                    cursor.execute("INSERT INTO employees (name, photo_path) VALUES (%s, %s)", (name, photo_path))
                    inserted_count += 1

        conn.commit()
        conn.close()
        print(f"✅ Sync complete: {inserted_count} new record(s) written to MySQL.")
        return True
    except Exception as e:
        print(f"❌ Database synchronization error: {e}")
        return False

if __name__ == "__main__":
    sync_excel_to_mysql()
