"""Database layer for the Cloud Attendance Tracker application."""

from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Any

VALID_STATUSES = ("Present", "Absent", "Late", "Excused")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    instructor TEXT NOT NULL,
    credits INTEGER NOT NULL DEFAULT 3,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    roll_no TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    semester TEXT NOT NULL DEFAULT 'DS 7th',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attendance_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    course_id INTEGER NOT NULL,
    attendance_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Present', 'Absent', 'Late', 'Excused')),
    remarks TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(student_id, course_id, attendance_date),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_attendance_date ON attendance_records(attendance_date);
CREATE INDEX IF NOT EXISTS idx_attendance_course ON attendance_records(course_id);
CREATE INDEX IF NOT EXISTS idx_attendance_student ON attendance_records(student_id);
"""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection(db_path: str) -> sqlite3.Connection:
    """Create a configured SQLite connection with foreign keys enabled."""
    parent_dir = os.path.dirname(os.path.abspath(db_path))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str, seed_demo: bool = True) -> None:
    """Initialize schema safely (idempotent across concurrent workers) and optionally seed demo data."""
    conn = get_connection(db_path)
    try:
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
        except sqlite3.OperationalError:
            pass

        conn.executescript(SCHEMA_SQL)

        if seed_demo:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'seeded'"
            ).fetchone()
            if row is None:
                _insert_demo_data(conn)
                conn.execute(
                    "INSERT INTO app_meta (key, value) VALUES ('seeded', '1')"
                )
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def reset_demo_data(db_path: str) -> None:
    """Clear all existing records and restore clean demo seed data."""
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("DELETE FROM attendance_records;")
        conn.execute("DELETE FROM students;")
        conn.execute("DELETE FROM courses;")
        conn.execute("DELETE FROM app_meta WHERE key = 'seeded';")
        _insert_demo_data(conn)
        conn.execute("INSERT INTO app_meta (key, value) VALUES ('seeded', '1')")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _insert_demo_data(conn: sqlite3.Connection) -> None:
    """Populate realistic starter courses, students, and attendance logs."""
    now = utc_now_iso()

    courses = [
        ("CC-401", "Cloud Computing", "Laraib Noor", 3, now),
        ("DS-402", "Distributed Data Systems", "Dr. Ayesha Khan", 3, now),
        ("AI-405", "MLOps & Cloud Deployment", "Engr. Bilal Ahmed", 3, now),
    ]
    conn.executemany(
        "INSERT INTO courses (code, name, instructor, credits, created_at) VALUES (?, ?, ?, ?, ?)",
        courses,
    )

    students = [
        ("DS-2101", "Ayesha Siddiqui", "ayesha.siddiqui@uni.edu", "DS 7th", now),
        ("DS-2102", "Hamza Tariq", "hamza.tariq@uni.edu", "DS 7th", now),
        ("DS-2103", "Fatima Noor", "fatima.noor@uni.edu", "DS 7th", now),
        ("DS-2104", "Usman Farooq", "usman.farooq@uni.edu", "DS 7th", now),
        ("DS-2105", "Zainab Raza", "zainab.raza@uni.edu", "DS 7th", now),
        ("DS-2106", "Saad Mahmood", "saad.mahmood@uni.edu", "DS 7th", now),
        ("DS-2107", "Hira Malik", "hira.malik@uni.edu", "DS 7th", now),
        ("DS-2108", "Bilal Qureshi", "bilal.qureshi@uni.edu", "DS 7th", now),
    ]
    conn.executemany(
        "INSERT INTO students (roll_no, full_name, email, semester, created_at) VALUES (?, ?, ?, ?, ?)",
        students,
    )

    course_rows = {
        r["code"]: r["id"]
        for r in conn.execute("SELECT id, code FROM courses").fetchall()
    }
    student_rows = {
        r["roll_no"]: r["id"]
        for r in conn.execute("SELECT id, roll_no FROM students").fetchall()
    }

    today = date.today()
    # Deterministic sample patterns across 5 recent sessions for CC-401 and 3 for DS-402
    cc_dates = [(today - timedelta(days=offset)).isoformat() for offset in (8, 6, 4, 2, 0)]
    ds_dates = [(today - timedelta(days=offset)).isoformat() for offset in (5, 3, 1)]

    cc_patterns = {
        "DS-2101": ["Present", "Present", "Present", "Present", "Present"],
        "DS-2102": ["Present", "Late", "Present", "Present", "Present"],
        "DS-2103": ["Present", "Present", "Absent", "Present", "Present"],
        "DS-2104": ["Absent", "Present", "Absent", "Late", "Absent"],     # Shortage
        "DS-2105": ["Present", "Present", "Present", "Excused", "Present"],
        "DS-2106": ["Present", "Absent", "Present", "Absent", "Present"],  # Warning
        "DS-2107": ["Absent", "Absent", "Present", "Absent", "Absent"],    # Shortage
        "DS-2108": ["Present", "Present", "Late", "Present", "Present"],
    }

    ds_patterns = {
        "DS-2101": ["Present", "Present", "Present"],
        "DS-2102": ["Present", "Present", "Late"],
        "DS-2103": ["Present", "Absent", "Present"],
        "DS-2104": ["Absent", "Absent", "Present"],
        "DS-2105": ["Present", "Present", "Present"],
        "DS-2106": ["Present", "Present", "Absent"],
        "DS-2107": ["Absent", "Present", "Absent"],
        "DS-2108": ["Present", "Excused", "Present"],
    }

    records = []
    for roll_no, statuses in cc_patterns.items():
        for dt, status in zip(cc_dates, statuses):
            remark = "Medical leave" if status == "Excused" else ""
            records.append(
                (student_rows[roll_no], course_rows["CC-401"], dt, status, remark, now)
            )

    for roll_no, statuses in ds_patterns.items():
        for dt, status in zip(ds_dates, statuses):
            remark = "Academic event" if status == "Excused" else ""
            records.append(
                (student_rows[roll_no], course_rows["DS-402"], dt, status, remark, now)
            )

    conn.executemany(
        """
        INSERT INTO attendance_records
            (student_id, course_id, attendance_date, status, remarks, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        records,
    )


def compute_eligibility(present: int, late: int, absent: int, excused: int) -> dict[str, Any]:
    """Compute attendance percentage and eligibility tier from status counts."""
    effective_total = present + late + absent
    attended = present + late
    total_marked = effective_total + excused

    if effective_total == 0:
        if excused > 0:
            return {
                "percentage": 100.0,
                "label": "Excused",
                "badge_class": "badge-info",
                "effective_total": 0,
                "attended": 0,
                "total_marked": total_marked,
            }
        return {
            "percentage": None,
            "label": "No Records",
            "badge_class": "badge-neutral",
            "effective_total": 0,
            "attended": 0,
            "total_marked": 0,
        }

    pct = round((attended / effective_total) * 100.0, 1)
    if pct >= 75.0:
        label, badge_class = "Eligible", "badge-success"
    elif pct >= 65.0:
        label, badge_class = "Warning", "badge-warning"
    else:
        label, badge_class = "Shortage", "badge-danger"

    return {
        "percentage": pct,
        "label": label,
        "badge_class": badge_class,
        "effective_total": effective_total,
        "attended": attended,
        "total_marked": total_marked,
    }


def check_db_health(conn: sqlite3.Connection) -> tuple[bool, str]:
    """Verify database connectivity and core tables."""
    try:
        conn.execute("SELECT 1").fetchone()
        conn.execute("SELECT COUNT(*) FROM courses").fetchone()
        return True, "connected"
    except sqlite3.Error as exc:
        return False, str(exc)


def fetch_student_summaries(
    conn: sqlite3.Connection,
    search: str = "",
    course_id: int | None = None,
) -> list[dict[str, Any]]:
    """Return all students with aggregated attendance statistics."""
    params: list[Any] = []
    join_filter = ""
    if course_id is not None:
        join_filter = "AND ar.course_id = ?"
        params.append(course_id)

    where_clauses: list[str] = []
    if search:
        like = f"%{search.strip()}%"
        where_clauses.append("(s.roll_no LIKE ? OR s.full_name LIKE ? OR s.email LIKE ?)")
        params.extend([like, like, like])

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    query = f"""
        SELECT
            s.id,
            s.roll_no,
            s.full_name,
            s.email,
            s.semester,
            s.created_at,
            SUM(CASE WHEN ar.status = 'Present' THEN 1 ELSE 0 END) AS present_count,
            SUM(CASE WHEN ar.status = 'Late' THEN 1 ELSE 0 END) AS late_count,
            SUM(CASE WHEN ar.status = 'Absent' THEN 1 ELSE 0 END) AS absent_count,
            SUM(CASE WHEN ar.status = 'Excused' THEN 1 ELSE 0 END) AS excused_count
        FROM students s
        LEFT JOIN attendance_records ar
            ON ar.student_id = s.id {join_filter}
        {where_sql}
        GROUP BY s.id
        ORDER BY s.roll_no ASC
    """
    rows = conn.execute(query, params).fetchall()

    results: list[dict[str, Any]] = []
    for row in rows:
        p = row["present_count"] or 0
        l = row["late_count"] or 0
        a = row["absent_count"] or 0
        e = row["excused_count"] or 0
        metrics = compute_eligibility(p, l, a, e)
        results.append(
            {
                "id": row["id"],
                "roll_no": row["roll_no"],
                "full_name": row["full_name"],
                "email": row["email"],
                "semester": row["semester"],
                "created_at": row["created_at"],
                "present": p,
                "late": l,
                "absent": a,
                "excused": e,
                **metrics,
            }
        )
    return results


def fetch_course_summaries(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all courses with session counts and average attendance rate."""
    rows = conn.execute(
        """
        SELECT
            c.id,
            c.code,
            c.name,
            c.instructor,
            c.credits,
            c.created_at,
            COUNT(DISTINCT ar.attendance_date) AS session_count,
            SUM(CASE WHEN ar.status = 'Present' THEN 1 ELSE 0 END) AS present_count,
            SUM(CASE WHEN ar.status = 'Late' THEN 1 ELSE 0 END) AS late_count,
            SUM(CASE WHEN ar.status = 'Absent' THEN 1 ELSE 0 END) AS absent_count,
            SUM(CASE WHEN ar.status = 'Excused' THEN 1 ELSE 0 END) AS excused_count
        FROM courses c
        LEFT JOIN attendance_records ar ON ar.course_id = c.id
        GROUP BY c.id
        ORDER BY c.code ASC
        """
    ).fetchall()

    courses: list[dict[str, Any]] = []
    for row in rows:
        p = row["present_count"] or 0
        l = row["late_count"] or 0
        a = row["absent_count"] or 0
        e = row["excused_count"] or 0
        metrics = compute_eligibility(p, l, a, e)
        courses.append(
            {
                "id": row["id"],
                "code": row["code"],
                "name": row["name"],
                "instructor": row["instructor"],
                "credits": row["credits"],
                "created_at": row["created_at"],
                "session_count": row["session_count"] or 0,
                "present": p,
                "late": l,
                "absent": a,
                "excused": e,
                **metrics,
            }
        )
    return courses
