# HireLens AI

**HireLens AI** is an AI-assisted, multi-tenant recruitment and human-led interview management platform built with Django and the official Django MongoDB Backend.

## Key Capabilities

- **Multi-Tenant Workspaces & RBAC:** Shared MongoDB Atlas database with organization-level access isolation and five roles (`Super Admin`, `Senior HR / Organization Admin`, `HR`, `Interviewer`, `Candidate`).
- **Authentication & Team Onboarding:** Email-based authentication with brute-force lockout protection, candidate & organization registration, password reset/change, active organization switching, and single-use copyable invitation links.
- **ATS & Resume Intelligence (Phase 3):** Job postings, bulk PDF/DOCX resume parsing (`PyMuPDF`, `python-docx`), deterministic skill matching, shortlisting, candidate comparison, and talent pool management.
- **Explainable GitHub Verification:** Public GitHub REST API analysis with `radon` and Python `ast` code complexity/documentation inspection, alias-based skill verification, and neutral handling of missing/private GitHub profiles.
- **Human-Led Interview Management (Phase 5):** Custom interview templates, multi-round panels, FullCalendar & `.ics` scheduling, one-click private Daily.co rooms, structured interviewer notes, and mandatory recommendation reasoning.
- **Grounded Gemini AI Assistance (Phase 6):** Candidate overviews, skill gap analysis, natural-language resume search, adaptive follow-up question suggestions, and HR-verified feedback drafts via the official `google-genai` SDK.
- **Hiring Decisions, Verified Feedback & Appeals (Phase 7):** Panel recommendations with draft/revision support, confidential HR-interviewer clarification threads, Senior-HR-only final approvals (including pre-interview rejections) with ATS bypass prevention, human-verified feedback publication gate, candidate appeals, and searchable candidate timelines preserving reapplications.
- **Talent Pool, Digital Offers & Onboarding (Phase 8):** Organization-scoped talent pool management, Senior-HR-approved digital offer letters with frozen snapshots and protected ReportLab PDFs, candidate accept/decline/expiry handling, joining checklists, protected demo joining document review, HR joining confirmation (`HIRED`), and integrated role dashboards.
- **Privacy Controls & Phase 9A Audit:** Candidate self-service JSON export, Senior HR candidate dossier export, authorized organization-scoped candidate data erasure (`PROTECTED_UPLOADS_ROOT` cleanup + `CandidateTimelineEvent.authorized_erase()`), open-redirect/SSRF hardening, and Admin workflow field locks.

## Documentation Index

- [Project Specification](PROJECT_SPEC.md) — Complete functional requirements, guardrails, app architecture, role permission matrix, and recruitment workflow.
- [Database Schema](DATABASE_SCHEMA.md) — MongoDB collections, embedded models, references, and indexes.
- [Development Plan](DEVELOPMENT_PLAN.md) — Phased implementation checklist and milestones.
- [QA Report](QA_REPORT.md) — Phase 9A end-to-end verification, issues discovered, fixes, and test counts.
- [UI Review](UI_REVIEW.md) — Phase 9B visual design system polish, simplified dashboards, and 4-viewport Chrome verification.
- [API Verification](API_VERIFICATION.md) — External Gemini, Daily.co, and GitHub API configuration status and free-tier setup guide.
- [Feature Verification](FEATURE_VERIFICATION.md) — Requirement-by-requirement verification matrix against `PROJECT_SPEC.md`.
- [Security Review](SECURITY_REVIEW.md) — Multi-tenancy, RBAC, upload/SSRF/XSS/redirect, and Admin lockdown review.
- [Manual Testing Guide](MANUAL_TESTING.md) — Role-based manual verification checklist.

## Local Setup

### Prerequisites

- Python 3.12+ (verified on Python 3.13.7)
- A MongoDB Atlas cluster (or local MongoDB 7.0+ instance)
- API keys (for Phases 4–6): Gemini API key, Daily.co API key, optional GitHub personal access token

### Installation & Configuration

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Create .env from template
Copy-Item .env.example .env

# 4. Generate a secure DJANGO_SECRET_KEY
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Edit `.env` and set:
- `DJANGO_SECRET_KEY` (the generated key above)
- `MONGODB_URI` (your MongoDB Atlas `mongodb+srv://...` URI or local `mongodb://localhost:27017/`)
- `MONGODB_DB_NAME=hirelens_ai`
- `MONGODB_TEST_DB_NAME=hirelens_ai_test`
- Optional API keys: `GITHUB_API_TOKEN` (higher GitHub REST limits), `DAILY_API_KEY`, `DAILY_DOMAIN`, `VIDEO_PROVIDER=daily` (one-click private Daily.co interview rooms; manual HTTPS links remain supported as fallback), `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `AI_ENABLED=True` (grounded Gemini AI assistance via the Interactions API with `store=False` and deterministic fallbacks when omitted)

### Database Migration & First Super Admin

```powershell
# 1. Verify Django configuration
python manage.py check

# 2. Apply migrations to MongoDB
python manage.py migrate

# 3. Create the first Super Admin account (prompts for email, full name, and password)
python manage.py createsuperuser

# 4. Start the development server
python manage.py runserver
```

### Testing Locally

```powershell
# Run automated tests against the separate MONGODB_TEST_DB_NAME database
python manage.py test

# Optional (development only): seed fictional demo organizations, users, jobs, and applications
python manage.py seed_demo
# Or specify a password explicitly:
python manage.py seed_demo --password "YourDemoPassword123!"
```

- **Password reset testing:** When `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend` (default in `.env.example`), password reset emails and invitation notices print directly to the `runserver` terminal.
- **Invitation testing:** Senior HR / Organization Admins can create invitations under **Team & Invitations** and copy the generated single-use invitation link directly from the page without needing an external SMTP server.

## Render Deployment Notes

- Set `DJANGO_DEBUG=False`, a strong `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `MONGODB_URI`, and API keys in Render environment variables.
- Mount a Render Persistent Disk and set `MEDIA_ROOT` to the mounted disk path so uploaded resumes, organization logos, joining documents, and generated offer PDFs persist across deploys.
- Serve static files with WhiteNoise and run the web process with Gunicorn (`gunicorn hirelens.wsgi:application`).
