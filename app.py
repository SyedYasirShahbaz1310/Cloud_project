"""Cloud Attendance Tracker — Flask Web Application for Cloud Computing (DS 7th)."""

from __future__ import annotations

import csv
import importlib.metadata
import io
import logging
import os
import platform
import sqlite3
import sys
import time
from datetime import date, datetime, timezone
from typing import Any

from flask import (
    Flask,
    Response,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from db import (
    VALID_STATUSES,
    check_db_health,
    compute_eligibility,
    fetch_course_summaries,
    fetch_student_summaries,
    get_connection,
    init_db,
    reset_demo_data,
    utc_now_iso,
)

APP_VERSION = "1.0.0"
APP_STARTED_AT = datetime.now(timezone.utc)


def _configure_logging(app: Flask) -> None:
    """Configure stdout logging so Render / PaaS log streams capture requests cleanly."""
    if not app.logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s in %(module)s: %(message)s")
        )
        app.logger.addHandler(handler)
    app.logger.setLevel(logging.INFO)


def _safe_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes in exported CSV text cells."""
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _is_valid_iso_date(value: str) -> bool:
    """Validate YYYY-MM-DD date strings."""
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _detect_environment() -> dict[str, str]:
    """Identify whether the app is running on Render, Vercel, or locally."""
    on_render = os.environ.get("RENDER", "").lower() == "true"
    on_vercel = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
    if on_render:
        plat = "Render PaaS"
    elif on_vercel:
        plat = "Vercel Serverless"
    else:
        plat = "Local Development"

    return {
        "platform": plat,
        "is_cloud": "true" if (on_render or on_vercel) else "false",
        "service_name": os.environ.get(
            "RENDER_SERVICE_NAME",
            os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "cloud-attendance-app"),
        ),
        "render_url": os.environ.get("RENDER_EXTERNAL_URL", ""),
        "git_commit": (
            os.environ.get("RENDER_GIT_COMMIT")
            or os.environ.get("VERCEL_GIT_COMMIT_SHA")
            or ""
        )[:7],
        "python_version": platform.python_version(),
        "flask_version": importlib.metadata.version("flask"),
    }


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(__name__, instance_relative_config=True)

    is_vercel = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
    fallback_db = (
        "/tmp/attendance.db"
        if is_vercel
        else os.path.join(app.instance_path, "attendance.db")
    )
    default_db = os.environ.get("DATABASE_PATH", fallback_db)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get(
            "SECRET_KEY", "dev-cloud-attendance-secret-key-change-in-prod"
        ),
        DATABASE=default_db,
        SEED_DEMO=True,
    )
    if test_config:
        app.config.update(test_config)

    _configure_logging(app)
    init_db(app.config["DATABASE"], seed_demo=app.config["SEED_DEMO"])

    def get_db() -> sqlite3.Connection:
        if "db" not in g:
            if not os.path.exists(app.config["DATABASE"]):
                init_db(app.config["DATABASE"], seed_demo=app.config["SEED_DEMO"])
            g.db = get_connection(app.config["DATABASE"])
        return g.db

    @app.teardown_appcontext
    def close_db(exception: BaseException | None = None) -> None:
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.before_request
    def start_timer() -> None:
        g.req_start = time.perf_counter()

    @app.after_request
    def log_request(response: Response) -> Response:
        if request.path.startswith("/static/"):
            return response
        elapsed_ms = round((time.perf_counter() - getattr(g, "req_start", time.perf_counter())) * 1000, 1)
        app.logger.info(
            "%s %s -> %s (%.1f ms)",
            request.method,
            request.path,
            response.status_code,
            elapsed_ms,
        )
        return response

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        return {
            "app_version": APP_VERSION,
            "cloud_env": _detect_environment(),
            "today_iso": date.today().isoformat(),
        }

    # ------------------------------------------------------------------
    # Health Check & System Telemetry (Render Health Check Path: /health)
    # ------------------------------------------------------------------
    @app.route("/health")
    def health() -> Response | tuple[str, int]:
        db_ok, db_msg = check_db_health(get_db())
        wants_json = (
            request.args.get("format") == "json"
            or "application/json" in request.headers.get("Accept", "")
        )
        if wants_json:
            status_code = 200 if db_ok else 500
            return (
                jsonify(
                    {
                        "status": "ok" if db_ok else "error",
                        "database": db_msg,
                        "timestamp": utc_now_iso(),
                        "version": APP_VERSION,
                    }
                ),
                status_code,
            )
        if not db_ok:
            return Response("Database error", status=500, mimetype="text/plain")
        return Response("OK", status=200, mimetype="text/plain")

    @app.route("/api/status")
    def api_status() -> tuple[Response, int]:
        conn = get_db()
        db_ok, db_msg = check_db_health(conn)
        uptime_seconds = int((datetime.now(timezone.utc) - APP_STARTED_AT).total_seconds())
        counts = {"courses": 0, "students": 0, "records": 0}
        if db_ok:
            counts["courses"] = conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
            counts["students"] = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
            counts["records"] = conn.execute("SELECT COUNT(*) FROM attendance_records").fetchone()[0]

        return (
            jsonify(
                {
                    "app": "Cloud Attendance Tracker",
                    "version": APP_VERSION,
                    "status": "healthy" if db_ok else "degraded",
                    "database": {"engine": "SQLite3", "status": db_msg},
                    "uptime_seconds": uptime_seconds,
                    "started_at": APP_STARTED_AT.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "environment": _detect_environment(),
                    "counts": counts,
                }
            ),
            200 if db_ok else 500,
        )

    # ------------------------------------------------------------------
    # Web Pages
    # ------------------------------------------------------------------
    @app.route("/")
    def dashboard() -> str:
        conn = get_db()
        students = fetch_student_summaries(conn)
        courses = fetch_course_summaries(conn)

        total_students = len(students)
        total_courses = len(courses)
        total_records = conn.execute("SELECT COUNT(*) FROM attendance_records").fetchone()[0]

        rated_students = [s for s in students if s["percentage"] is not None]
        avg_attendance = (
            round(sum(s["percentage"] for s in rated_students) / len(rated_students), 1)
            if rated_students
            else 0.0
        )
        at_risk_students = [
            s for s in students if s["percentage"] is not None and s["percentage"] < 75.0
        ]
        at_risk_students.sort(key=lambda item: item["percentage"])

        today_str = date.today().isoformat()
        today_stats = conn.execute(
            """
            SELECT
                COUNT(*) AS marked_today,
                SUM(CASE WHEN status IN ('Present', 'Late') THEN 1 ELSE 0 END) AS attended_today
            FROM attendance_records
            WHERE attendance_date = ?
            """,
            (today_str,),
        ).fetchone()

        recent_sessions = conn.execute(
            """
            SELECT
                ar.attendance_date,
                c.id AS course_id,
                c.code AS course_code,
                c.name AS course_name,
                COUNT(*) AS total_marked,
                SUM(CASE WHEN ar.status = 'Present' THEN 1 ELSE 0 END) AS present_count,
                SUM(CASE WHEN ar.status = 'Late' THEN 1 ELSE 0 END) AS late_count,
                SUM(CASE WHEN ar.status = 'Absent' THEN 1 ELSE 0 END) AS absent_count,
                SUM(CASE WHEN ar.status = 'Excused' THEN 1 ELSE 0 END) AS excused_count
            FROM attendance_records ar
            JOIN courses c ON c.id = ar.course_id
            GROUP BY ar.attendance_date, c.id
            ORDER BY ar.attendance_date DESC, c.code ASC
            LIMIT 6
            """
        ).fetchall()

        return render_template(
            "dashboard.html",
            total_students=total_students,
            total_courses=total_courses,
            total_records=total_records,
            avg_attendance=avg_attendance,
            at_risk_students=at_risk_students,
            courses=courses,
            students=students,
            today_marked=today_stats["marked_today"] or 0,
            today_attended=today_stats["attended_today"] or 0,
            recent_sessions=recent_sessions,
        )

    @app.route("/attendance", methods=["GET", "POST"])
    def attendance() -> str | Response:
        conn = get_db()
        courses = conn.execute("SELECT * FROM courses ORDER BY code ASC").fetchall()
        students = conn.execute("SELECT * FROM students ORDER BY roll_no ASC").fetchall()

        if request.method == "POST":
            course_id_raw = request.form.get("course_id", "").strip()
            att_date = request.form.get("attendance_date", "").strip()

            if not course_id_raw.isdigit() or not _is_valid_iso_date(att_date):
                flash("Please select a valid course and date (YYYY-MM-DD).", "danger")
                return redirect(url_for("attendance"))

            course_id = int(course_id_raw)
            course = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
            if course is None:
                flash("Selected course was not found.", "danger")
                return redirect(url_for("attendance"))

            now = utc_now_iso()
            saved_count = 0
            for student in students:
                sid = student["id"]
                status = request.form.get(f"status_{sid}", "").strip()
                if status not in VALID_STATUSES:
                    continue
                remarks = request.form.get(f"remarks_{sid}", "").strip()[:200]
                conn.execute(
                    """
                    INSERT INTO attendance_records
                        (student_id, course_id, attendance_date, status, remarks, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(student_id, course_id, attendance_date)
                    DO UPDATE SET
                        status = excluded.status,
                        remarks = excluded.remarks,
                        updated_at = excluded.updated_at
                    """,
                    (sid, course_id, att_date, status, remarks, now),
                )
                saved_count += 1

            conn.commit()
            flash(
                f"Saved attendance for {saved_count} student(s) in {course['code']} on {att_date}.",
                "success",
            )
            return redirect(
                url_for("attendance", course_id=course_id, attendance_date=att_date)
            )

        selected_course_id: int | None = None
        course_param = request.args.get("course_id", "").strip()
        if course_param.isdigit():
            selected_course_id = int(course_param)
        elif courses:
            selected_course_id = courses[0]["id"]

        att_date = request.args.get("attendance_date", date.today().isoformat()).strip()
        if not _is_valid_iso_date(att_date):
            att_date = date.today().isoformat()

        existing_map: dict[int, sqlite3.Row] = {}
        if selected_course_id is not None:
            rows = conn.execute(
                """
                SELECT student_id, status, remarks
                FROM attendance_records
                WHERE course_id = ? AND attendance_date = ?
                """,
                (selected_course_id, att_date),
            ).fetchall()
            existing_map = {r["student_id"]: r for r in rows}

        selected_course = next(
            (c for c in courses if c["id"] == selected_course_id), None
        )

        return render_template(
            "attendance.html",
            courses=courses,
            students=students,
            selected_course=selected_course,
            selected_course_id=selected_course_id,
            attendance_date=att_date,
            existing_map=existing_map,
            valid_statuses=VALID_STATUSES,
        )

    @app.route("/students")
    def students_list() -> str:
        conn = get_db()
        search = request.args.get("q", "").strip()
        course_id_raw = request.args.get("course_id", "").strip()
        course_id = int(course_id_raw) if course_id_raw.isdigit() else None

        students = fetch_student_summaries(conn, search=search, course_id=course_id)
        courses = conn.execute("SELECT id, code, name FROM courses ORDER BY code ASC").fetchall()
        return render_template(
            "students.html",
            students=students,
            courses=courses,
            search=search,
            selected_course_id=course_id,
        )

    @app.route("/students/add", methods=["POST"])
    def add_student() -> Response:
        roll_no = request.form.get("roll_no", "").strip().upper()
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip()
        semester = request.form.get("semester", "DS 7th").strip() or "DS 7th"

        if not roll_no or not full_name:
            flash("Roll Number and Full Name are required.", "danger")
            return redirect(url_for("students_list"))

        conn = get_db()
        try:
            conn.execute(
                """
                INSERT INTO students (roll_no, full_name, email, semester, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (roll_no, full_name, email, semester, utc_now_iso()),
            )
            conn.commit()
            flash(f"Added student {full_name} ({roll_no}).", "success")
        except sqlite3.IntegrityError:
            flash(f"A student with roll number '{roll_no}' already exists.", "danger")

        return redirect(url_for("students_list"))

    @app.route("/students/<int:student_id>")
    def student_detail(student_id: int) -> str | tuple[str, int]:
        conn = get_db()
        student = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
        if student is None:
            return render_template("error.html", code=404, message="Student not found."), 404

        summary = fetch_student_summaries(conn, search=student["roll_no"])
        student_summary = next((s for s in summary if s["id"] == student_id), None)

        course_rows = conn.execute(
            """
            SELECT
                c.id,
                c.code,
                c.name,
                c.instructor,
                SUM(CASE WHEN ar.status = 'Present' THEN 1 ELSE 0 END) AS present_count,
                SUM(CASE WHEN ar.status = 'Late' THEN 1 ELSE 0 END) AS late_count,
                SUM(CASE WHEN ar.status = 'Absent' THEN 1 ELSE 0 END) AS absent_count,
                SUM(CASE WHEN ar.status = 'Excused' THEN 1 ELSE 0 END) AS excused_count
            FROM courses c
            LEFT JOIN attendance_records ar
                ON ar.course_id = c.id AND ar.student_id = ?
            GROUP BY c.id
            ORDER BY c.code ASC
            """,
            (student_id,),
        ).fetchall()

        per_course = []
        for row in course_rows:
            p = row["present_count"] or 0
            l = row["late_count"] or 0
            a = row["absent_count"] or 0
            e = row["excused_count"] or 0
            per_course.append(
                {
                    "id": row["id"],
                    "code": row["code"],
                    "name": row["name"],
                    "instructor": row["instructor"],
                    "present": p,
                    "late": l,
                    "absent": a,
                    "excused": e,
                    **compute_eligibility(p, l, a, e),
                }
            )

        logs = conn.execute(
            """
            SELECT
                ar.attendance_date,
                ar.status,
                ar.remarks,
                ar.updated_at,
                c.code AS course_code,
                c.name AS course_name
            FROM attendance_records ar
            JOIN courses c ON c.id = ar.course_id
            WHERE ar.student_id = ?
            ORDER BY ar.attendance_date DESC, c.code ASC
            """,
            (student_id,),
        ).fetchall()

        return render_template(
            "student_detail.html",
            student=student_summary,
            per_course=per_course,
            logs=logs,
        )

    @app.route("/students/<int:student_id>/edit", methods=["POST"])
    def edit_student(student_id: int) -> Response:
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip()
        semester = request.form.get("semester", "DS 7th").strip() or "DS 7th"

        if not full_name:
            flash("Full Name cannot be empty.", "danger")
            return redirect(url_for("student_detail", student_id=student_id))

        conn = get_db()
        conn.execute(
            "UPDATE students SET full_name = ?, email = ?, semester = ? WHERE id = ?",
            (full_name, email, semester, student_id),
        )
        conn.commit()
        flash("Student profile updated.", "success")
        return redirect(url_for("student_detail", student_id=student_id))

    @app.route("/students/<int:student_id>/delete", methods=["POST"])
    def delete_student(student_id: int) -> Response:
        conn = get_db()
        student = conn.execute(
            "SELECT full_name, roll_no FROM students WHERE id = ?", (student_id,)
        ).fetchone()
        if student is None:
            flash("Student not found.", "danger")
            return redirect(url_for("students_list"))

        conn.execute("DELETE FROM students WHERE id = ?", (student_id,))
        conn.commit()
        flash(
            f"Removed student {student['full_name']} ({student['roll_no']}).",
            "info",
        )
        return redirect(url_for("students_list"))

    @app.route("/courses")
    def courses_list() -> str:
        conn = get_db()
        courses = fetch_course_summaries(conn)
        return render_template("courses.html", courses=courses)

    @app.route("/courses/add", methods=["POST"])
    def add_course() -> Response:
        code = request.form.get("code", "").strip().upper()
        name = request.form.get("name", "").strip()
        instructor = request.form.get("instructor", "").strip()
        credits_raw = request.form.get("credits", "3").strip()

        if not code or not name or not instructor:
            flash("Course Code, Name, and Instructor are required.", "danger")
            return redirect(url_for("courses_list"))

        try:
            credits = max(1, min(6, int(credits_raw)))
        except ValueError:
            credits = 3

        conn = get_db()
        try:
            conn.execute(
                """
                INSERT INTO courses (code, name, instructor, credits, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (code, name, instructor, credits, utc_now_iso()),
            )
            conn.commit()
            flash(f"Added course {code}: {name}.", "success")
        except sqlite3.IntegrityError:
            flash(f"Course code '{code}' already exists.", "danger")

        return redirect(url_for("courses_list"))

    @app.route("/courses/<int:course_id>/delete", methods=["POST"])
    def delete_course(course_id: int) -> Response:
        conn = get_db()
        course = conn.execute(
            "SELECT code, name FROM courses WHERE id = ?", (course_id,)
        ).fetchone()
        if course is None:
            flash("Course not found.", "danger")
            return redirect(url_for("courses_list"))

        conn.execute("DELETE FROM courses WHERE id = ?", (course_id,))
        conn.commit()
        flash(f"Deleted course {course['code']} ({course['name']}).", "info")
        return redirect(url_for("courses_list"))

    @app.route("/reports")
    def reports() -> str:
        conn = get_db()
        course_id_raw = request.args.get("course_id", "").strip()
        status_filter = request.args.get("status", "").strip()
        date_from = request.args.get("date_from", "").strip()
        date_to = request.args.get("date_to", "").strip()

        course_id = int(course_id_raw) if course_id_raw.isdigit() else None
        if status_filter not in VALID_STATUSES:
            status_filter = ""
        if date_from and not _is_valid_iso_date(date_from):
            date_from = ""
        if date_to and not _is_valid_iso_date(date_to):
            date_to = ""

        where_clauses = []
        params: list[Any] = []
        if course_id is not None:
            where_clauses.append("ar.course_id = ?")
            params.append(course_id)
        if status_filter:
            where_clauses.append("ar.status = ?")
            params.append(status_filter)
        if date_from:
            where_clauses.append("ar.attendance_date >= ?")
            params.append(date_from)
        if date_to:
            where_clauses.append("ar.attendance_date <= ?")
            params.append(date_to)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        logs = conn.execute(
            f"""
            SELECT
                ar.id,
                ar.attendance_date,
                ar.status,
                ar.remarks,
                ar.updated_at,
                s.id AS student_id,
                s.roll_no,
                s.full_name,
                c.code AS course_code,
                c.name AS course_name
            FROM attendance_records ar
            JOIN students s ON s.id = ar.student_id
            JOIN courses c ON c.id = ar.course_id
            {where_sql}
            ORDER BY ar.attendance_date DESC, c.code ASC, s.roll_no ASC
            LIMIT 250
            """,
            params,
        ).fetchall()

        courses = conn.execute("SELECT id, code, name FROM courses ORDER BY code ASC").fetchall()
        student_summaries = fetch_student_summaries(conn, course_id=course_id)

        return render_template(
            "reports.html",
            logs=logs,
            courses=courses,
            student_summaries=student_summaries,
            selected_course_id=course_id,
            status_filter=status_filter,
            date_from=date_from,
            date_to=date_to,
            valid_statuses=VALID_STATUSES,
        )

    @app.route("/export/csv")
    def export_csv() -> Response:
        conn = get_db()
        export_type = request.args.get("type", "summary").strip()
        course_id_raw = request.args.get("course_id", "").strip()
        course_id = int(course_id_raw) if course_id_raw.isdigit() else None

        output = io.StringIO()
        writer = csv.writer(output)

        if export_type == "logs":
            where_sql = "WHERE ar.course_id = ?" if course_id is not None else ""
            params = [course_id] if course_id is not None else []
            rows = conn.execute(
                f"""
                SELECT
                    ar.attendance_date,
                    c.code AS course_code,
                    c.name AS course_name,
                    s.roll_no,
                    s.full_name,
                    ar.status,
                    ar.remarks
                FROM attendance_records ar
                JOIN students s ON s.id = ar.student_id
                JOIN courses c ON c.id = ar.course_id
                {where_sql}
                ORDER BY ar.attendance_date DESC, c.code ASC, s.roll_no ASC
                """,
                params,
            ).fetchall()
            writer.writerow(
                ["Date", "Course Code", "Course Name", "Roll No", "Student Name", "Status", "Remarks"]
            )
            for row in rows:
                writer.writerow(
                    [
                        _safe_csv_cell(row["attendance_date"]),
                        _safe_csv_cell(row["course_code"]),
                        _safe_csv_cell(row["course_name"]),
                        _safe_csv_cell(row["roll_no"]),
                        _safe_csv_cell(row["full_name"]),
                        _safe_csv_cell(row["status"]),
                        _safe_csv_cell(row["remarks"]),
                    ]
                )
            filename = f"attendance_logs_{date.today().isoformat()}.csv"
        else:
            summaries = fetch_student_summaries(conn, course_id=course_id)
            writer.writerow(
                [
                    "Roll No",
                    "Full Name",
                    "Semester",
                    "Present",
                    "Late",
                    "Absent",
                    "Excused",
                    "Attendance %",
                    "Eligibility Status",
                ]
            )
            for s in summaries:
                pct_str = f"{s['percentage']}%" if s["percentage"] is not None else "N/A"
                writer.writerow(
                    [
                        _safe_csv_cell(s["roll_no"]),
                        _safe_csv_cell(s["full_name"]),
                        _safe_csv_cell(s["semester"]),
                        s["present"],
                        s["late"],
                        s["absent"],
                        s["excused"],
                        pct_str,
                        _safe_csv_cell(s["label"]),
                    ]
                )
            filename = f"attendance_summary_{date.today().isoformat()}.csv"

        return Response(
            output.getvalue(),
            status=200,
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.route("/cloud")
    def cloud_info() -> str:
        conn = get_db()
        db_ok, db_msg = check_db_health(conn)
        uptime_seconds = int((datetime.now(timezone.utc) - APP_STARTED_AT).total_seconds())
        return render_template(
            "cloud_info.html",
            db_ok=db_ok,
            db_msg=db_msg,
            uptime_seconds=uptime_seconds,
            started_at=APP_STARTED_AT.strftime("%Y-%m-%d %H:%M:%S UTC"),
        )

    @app.route("/demo/reset", methods=["POST"])
    def demo_reset() -> Response:
        reset_demo_data(app.config["DATABASE"])
        flash("Demo courses, students, and attendance records have been reset.", "info")
        return redirect(url_for("dashboard"))

    # ------------------------------------------------------------------
    # JSON REST API Endpoints
    # ------------------------------------------------------------------
    @app.route("/api/courses", methods=["GET"])
    def api_courses() -> Response:
        courses = fetch_course_summaries(get_db())
        return jsonify({"courses": courses, "count": len(courses)})

    @app.route("/api/students", methods=["GET", "POST"])
    def api_students() -> tuple[Response, int] | Response:
        conn = get_db()
        if request.method == "POST":
            data = request.get_json(silent=True) or {}
            roll_no = str(data.get("roll_no", "")).strip().upper()
            full_name = str(data.get("full_name", "")).strip()
            email = str(data.get("email", "")).strip()
            semester = str(data.get("semester", "DS 7th")).strip() or "DS 7th"

            if not roll_no or not full_name:
                return jsonify({"error": "roll_no and full_name are required"}), 400
            try:
                cur = conn.execute(
                    """
                    INSERT INTO students (roll_no, full_name, email, semester, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (roll_no, full_name, email, semester, utc_now_iso()),
                )
                conn.commit()
                return (
                    jsonify(
                        {
                            "id": cur.lastrowid,
                            "roll_no": roll_no,
                            "full_name": full_name,
                            "email": email,
                            "semester": semester,
                        }
                    ),
                    201,
                )
            except sqlite3.IntegrityError:
                return jsonify({"error": f"Duplicate roll_no: {roll_no}"}), 409

        students = fetch_student_summaries(conn)
        return jsonify({"students": students, "count": len(students)})

    @app.route("/api/attendance", methods=["GET", "POST"])
    def api_attendance() -> tuple[Response, int] | Response:
        conn = get_db()
        if request.method == "POST":
            data = request.get_json(silent=True) or {}
            student_id = data.get("student_id")
            course_id = data.get("course_id")
            att_date = str(data.get("attendance_date", "")).strip()
            status = str(data.get("status", "")).strip()
            remarks = str(data.get("remarks", "")).strip()[:200]

            if (
                not isinstance(student_id, int)
                or not isinstance(course_id, int)
                or not _is_valid_iso_date(att_date)
                or status not in VALID_STATUSES
            ):
                return jsonify({"error": "Invalid attendance payload"}), 400

            student = conn.execute("SELECT id FROM students WHERE id = ?", (student_id,)).fetchone()
            course = conn.execute("SELECT id FROM courses WHERE id = ?", (course_id,)).fetchone()
            if student is None or course is None:
                return jsonify({"error": "Student or course not found"}), 404

            conn.execute(
                """
                INSERT INTO attendance_records
                    (student_id, course_id, attendance_date, status, remarks, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(student_id, course_id, attendance_date)
                DO UPDATE SET
                    status = excluded.status,
                    remarks = excluded.remarks,
                    updated_at = excluded.updated_at
                """,
                (student_id, course_id, att_date, status, remarks, utc_now_iso()),
            )
            conn.commit()
            return jsonify({"message": "Attendance recorded", "status": status}), 200

        rows = conn.execute(
            """
            SELECT
                ar.id,
                ar.attendance_date,
                ar.status,
                ar.remarks,
                s.roll_no,
                s.full_name,
                c.code AS course_code,
                c.name AS course_name
            FROM attendance_records ar
            JOIN students s ON s.id = ar.student_id
            JOIN courses c ON c.id = ar.course_id
            ORDER BY ar.attendance_date DESC
            LIMIT 100
            """
        ).fetchall()
        return jsonify({"records": [dict(r) for r in rows], "count": len(rows)})

    # ------------------------------------------------------------------
    # Error Handlers
    # ------------------------------------------------------------------
    @app.errorhandler(404)
    def not_found(err: Exception) -> tuple[Response | str, int]:
        if request.path.startswith("/api/"):
            return jsonify({"error": "Endpoint not found"}), 404
        return render_template("error.html", code=404, message="Page not found."), 404

    @app.errorhandler(500)
    def server_error(err: Exception) -> tuple[Response | str, int]:
        app.logger.exception("Unhandled server error: %s", err)
        if request.path.startswith("/api/"):
            return jsonify({"error": "Internal server error"}), 500
        return (
            render_template(
                "error.html",
                code=500,
                message="An unexpected server error occurred.",
            ),
            500,
        )

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    is_prod = (
        os.environ.get("FLASK_ENV") == "production"
        or os.environ.get("RENDER", "").lower() == "true"
        or bool(os.environ.get("VERCEL"))
    )
    app.run(host="0.0.0.0", port=port, debug=not is_prod)
