# HireLens AI

**HireLens AI** is an AI-assisted, multi-tenant recruitment and human-led interview management platform built with Django and the official Django MongoDB Backend.

## Key Capabilities

- **Multi-Tenant Workspaces:** Shared MongoDB Atlas database with organization-level access isolation and role-based permissions (`Super Admin`, `HR / Organization Admin`, `Interviewer`, `Candidate`).
- **ATS & Resume Intelligence:** Job postings, bulk PDF/DOCX resume parsing (`PyMuPDF`, `python-docx`), deterministic skill matching, shortlisting, candidate comparison, and talent pool management.
- **Explainable GitHub Verification:** Public GitHub REST API analysis with `radon` and Python `ast` code complexity/documentation inspection (missing GitHub data is treated neutrally).
- **Human-Led Interview Management:** Custom interview templates, multi-round panels, FullCalendar & `.ics` scheduling, one-click private Daily.co rooms, structured interviewer notes, and mandatory recommendation reasoning.
- **Grounded Gemini AI Assistance:** Candidate overviews, skill gap analysis, natural-language resume search, adaptive follow-up question suggestions, and HR-verified feedback drafts via the official `google-genai` SDK.
- **Hiring Decisions, History & Onboarding:** HR clarification threads, human-approved candidate feedback, candidate appeals, searchable candidate timelines preserving reapplications, ReportLab PDF offer letters, and onboarding document verification.

## Documentation Index

- [Project Specification](PROJECT_SPEC.md) — Complete functional requirements, guardrails, app architecture, role permission matrix, and recruitment workflow.
- [Database Schema](DATABASE_SCHEMA.md) — MongoDB collections, embedded models, references, and indexes.
- [Development Plan](DEVELOPMENT_PLAN.md) — Phased implementation checklist and milestones.

## Local Setup (Phase 1)

### Prerequisites

- Python 3.12+ (verified on Python 3.13.7)
- A MongoDB Atlas cluster (or local MongoDB instance with replica set for transactions)
- API keys (for Phase 5–6 features): Gemini API key, Daily.co API key, optional GitHub personal access token

### Installation

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment variables
Copy-Item .env.example .env
# Edit .env with your DJANGO_SECRET_KEY, MONGODB_URI, MONGODB_DB_NAME, and API keys

# 4. Run Django system checks
python manage.py check

# 5. Run migrations (once MONGODB_URI is configured)
python manage.py migrate

# 6. Start the development server
python manage.py runserver
```

## Render Deployment Notes

- Set `DJANGO_DEBUG=False`, a strong `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `MONGODB_URI`, and API keys in Render environment variables.
- Mount a Render Persistent Disk and set `MEDIA_ROOT` to the mounted disk path so uploaded resumes, joining documents, and generated offer PDFs persist across deploys.
- Serve static files with WhiteNoise and run the web process with Gunicorn (`gunicorn hirelens.wsgi:application`).
