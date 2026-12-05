# Cloud Attendance Tracker (`cloud-attendance-app`)

A production-ready Flask web application built for the **Cloud Computing (DS 7th Semester)** project, hosted on GitHub and deployed via **Render (PaaS)**.

## Features
- **Attendance Dashboard**: Real-time KPIs, course attendance overview, recent sessions, and automatic `< 75%` attendance shortage alerts.
- **Daily Attendance Console**: Mark `Present`, `Late`, `Absent`, or `Excused` per course and date with bulk toggles and idempotent updates.
- **Students & Courses Management**: Full CRUD workflows with unique roll numbers/course codes, individual student transcripts, and per-course breakdowns.
- **Reports & CSV Export**: Filter logs by course, status, or date range and export summary or detailed CSV reports.
- **Cloud PaaS Monitoring**: `/health` endpoint for Render health checks, `/api/status` telemetry, and `/cloud` shared-responsibility view.

## Local Setup (Windows / Linux / Mac)
```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# Linux / Mac:
source venv/bin/activate

pip install -r requirements.txt
python app.py
```
Open `http://127.0.0.1:5000` in your browser.

## Run Automated Tests
```bash
python -m unittest discover -s tests -v
```

## Render Deployment Settings (Free Hobby Plan)
- **Language / Runtime**: `Python 3`
- **Branch**: `main`
- **Build Command**: `pip install -r requirements.txt`
- **Start Command**: `gunicorn app:app`
- **Health Check Path**: `/health`
- **Instance Type**: `Free`
