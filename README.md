# HireLens AI

**HireLens AI** is an AI-assisted, multi-tenant recruitment and human-led interview management platform built with Django and MongoDB.

> **Portfolio Demonstration Notice:** HireLens AI is a personal portfolio and friends-only demonstration project — **not** a production-certified enterprise hiring platform. AI modules provide structured **advisory assistance only**; humans conduct interviews, review outputs, verify feedback, approve offers, and make every hiring decision.

---

## Main Features

- **Multi-Tenant Organization Isolation & RBAC:** Single shared MongoDB database scoped cleanly per `Organization` across five roles (`Super Admin`, `Senior HR / Organization Admin`, `HR`, `Interviewer`, `Candidate`).
- **Authentication & Team Onboarding:** Email login with failed-attempt lockout, password reset/change, active organization workspace switcher, and copyable single-use team invitation links.
- **ATS & Versioned Resume Processing:** Job creation/publishing/closing, bulk PDF/DOCX uploads (`PyMuPDF`, `python-docx`), deterministic skill-overlap matching, candidate comparison, search/filtering, and immutable recruitment timelines preserving reapplication history.
- **Persistent MongoDB GridFS File Storage:** Ephemeral-safe GridFS buckets (`core/storage.py`) persist candidate resumes, previous resume versions, organization logos, immutable issued offer PDFs, and joining document replacement history without public URL exposure.
- **Explainable GitHub Evidence:** Public GitHub repository analysis using Python `ast` and `radon` complexity/documentation metrics with alias-based skill verification and neutral treatment of missing/private profiles.
- **Human-Led Interview Management:** Custom interview templates, multi-round interviewer panels, FullCalendar views, `.ics` calendar exports, optional Daily.co private rooms with manual HTTPS fallback links, structured interview notes, and mandatory recommendation reasoning.
- **Grounded Gemini AI Assistance:** Candidate overview summaries, natural-language resume search, adaptive follow-up question suggestions, and HR-verified private feedback drafts via the official `google-genai` Interactions API (`store=False`) with deterministic local fallbacks.
- **Hiring Approvals, Appeals, Talent Pool, Offers & Onboarding:** Confidential HR–interviewer clarification threads, Senior-HR-only approval gates preventing ATS stage bypass, Senior-HR-approved feedback publication + candidate appeals, Talent Pool tracking, ReportLab PDF offer letters with frozen snapshots, joining checklists, protected demo joining document review, and HR joining confirmation (`HIRED`).
- **Privacy Controls:** Candidate self-service JSON export (`candidate_data_export`), Senior HR dossier export (`hr_candidate_export`), and organization-scoped authorized data erasure (`hr_candidate_erase`) cleaning both database records and GridFS files.

---

## Visual Preview (Fictional Demonstration Data)

| HR / Senior HR Workspace | Candidate Dossier & Timeline |
| :---: | :---: |
| ![HR Dashboard](docs/screenshots/hr-dashboard.png) | ![Candidate History](docs/screenshots/candidate-history.png) |

| Interviewer Workspace | Candidate Portal |
| :---: | :---: |
| ![Interviewer Workspace](docs/screenshots/interviewer-workspace.png) | ![Candidate Portal](docs/screenshots/candidate-portal.png) |

---

## Technology Stack

- **Backend:** Python 3.13.7, Django 6.1.4, Gunicorn 27.0.1, WhiteNoise 6.12.0
- **Database & Persistent Files:** MongoDB (official `django-mongodb-backend` 6.1.0, PyMongo 4.20.2 + GridFS)
- **AI & External Integrations:** Google GenAI SDK (`google-genai` 3.7.0, Interactions API), Daily.co REST API, GitHub REST API
- **Document & Code Analysis:** PyMuPDF (`2.2`), `python-docx` (`1.2.0`), ReportLab (`5.1.3`), `radon` (`6.0.1`), `icalendar` (`7.3.2`), Pillow (`13.0.0`)
- **Frontend:** Django Templates + Bootstrap 5.3 + Bootstrap Icons + custom responsive CSS (`static/css/main.css`)

---

## System Architecture & User Roles

- **Modular Django Monolith:** Organized cleanly into `core` (dashboards, permissions, GridFS storage adapter, notifications, health check), `accounts` (users, organizations, invitations), `recruitment` (jobs, ATS, resumes, timeline, talent pool), `github_analyzer`, `interviews` (templates, scheduling, Daily.co, decisions, appeals), `ai_assistant` (Gemini service & fallbacks), and `onboarding` (offer letters, PDF generator, checklists, joining documents).
- **Roles:**
  1. **Super Admin:** Platform-wide organization/user governance and aggregate metrics.
  2. **Senior HR / Organization Admin:** Final decision approvals, pre-interview rejections, appeal resolutions, feedback publication, offer approval/issuance, team invitations, and authorized data erasure.
  3. **HR:** Job management, ATS shortlisting, interview scheduling, clarifications, draft feedback/offers, talent pool, and onboarding review.
  4. **Interviewer:** Assigned interview workspace, live/note capture, optional AI prep/follow-up aids, structured scoring, recommendations, and clarification replies.
  5. **Candidate:** Job browsing, applications, versioned resumes, GitHub preview, upcoming interview join links, verified feedback/appeals, offers, and onboarding progress.

---

## Recruitment Workflow

`Candidate Applies` -> `HR Shortlists` -> `Panel Interview Scheduled` -> `Interviewer Evaluation & Recommendation` -> `HR Clarification / Review` -> `Senior HR Final Decision & Feedback Publication` -> `Offer Drafted & Senior HR Approved` -> `Offer PDF Issued -> Candidate Accepts` -> `Onboarding & Joining Docs Verified` -> **`HIRED`** *(or pre-interview Senior HR rejection -> verified feedback -> optional candidate appeal)*.

---

## Local Installation & Environment Setup

```powershell
# 1. Create and activate virtual environment (Python 3.13.7 recommended)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Create environment file
Copy-Item .env.example .env

# 4. Generate DJANGO_SECRET_KEY
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

### Key Environment Variables (`.env`)

- **Core:** `DJANGO_SECRET_KEY`, `DJANGO_DEBUG` (`True` locally, `False` in production), `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL`
- **MongoDB:** `MONGODB_URI` (Atlas SRV URI or local `mongodb://localhost:27017/`), `MONGODB_DB_NAME=hirelens_ai`, `MONGODB_TEST_DB_NAME=hirelens_ai_test`
- **Persistent Storage:** `FILE_STORAGE_BACKEND=auto` (`local` when `DEBUG=True`, `gridfs` automatically when `DEBUG=False`, or set explicitly)
- **Gemini AI (Optional Free Tier):** `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `AI_ENABLED=True`
- **Daily.co Video (Optional Free Tier):** `DAILY_API_KEY`, `DAILY_DOMAIN`, `VIDEO_PROVIDER=daily`
- **GitHub API (Optional Free PAT):** `GITHUB_API_TOKEN`

### Database Migration & Running Locally

```powershell
python manage.py check
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Optional fictional demonstration dataset (local/demo only — never run against private data):

```powershell
python manage.py seed_demo
```

---

## Deployment & External Service Setup

Full step-by-step instructions for **MongoDB Atlas (M0 Free Tier)**, **Render Free Web Services (`render.yaml`, `build.sh`, `start.sh`)**, **Render Outbound CIDR Allowlisting**, **Gemini API**, **Daily.co**, and **local-to-GridFS migration (`migrate_local_files_to_gridfs`)** are documented in:

- [Deployment Guide](DEPLOYMENT_GUIDE.md)
- [API Verification](API_VERIFICATION.md)
- [Final Project Report](FINAL_PROJECT_REPORT.md)
- [UI Review](UI_REVIEW.md)
- [QA Report](QA_REPORT.md)
- [Security Review](SECURITY_REVIEW.md)
- [Feature Verification](FEATURE_VERIFICATION.md)
- [Manual Testing Guide](MANUAL_TESTING.md)
- [Project Specification](PROJECT_SPEC.md)
- [Database Schema](DATABASE_SCHEMA.md)
- [Development Plan](DEVELOPMENT_PLAN.md)

---

## Testing & Verification Results

Run the automated test suite against the separate `hirelens_ai_test` database:

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test -v 2
```

**Observed Results (2026-12-08, Post-Phase 9C Changes):**
- `manage.py check --deploy --fail-level WARNING` *(simulated non-local prod env)*: `System check identified no issues (0 silenced).`
- `manage.py check`: `System check identified no issues (0 silenced).`
- `manage.py makemigrations --check --dry-run`: `No changes detected`
- `pip check`: `No broken requirements found.`
- `manage.py test -v 2`: **`Ran 73 tests in 391.845s — OK`** (`73 passed, 0 failed, 0 skipped`).

---

## Known Limitations

- **Free-Tier Hosting Limits:** Render Free services sleep after 15 minutes of inactivity (~30–50s cold starts) and run inside 512 MB RAM; MongoDB Atlas M0 provides 512 MB shared storage.
- **Network Allowlisting on Free Plans:** Render Free services share regional outbound CIDR ranges rather than dedicated static IPs, and Atlas M0 does not offer VPC peering.
- **Unconfigured Live External Credentials Locally:** Live MongoDB Atlas, Gemini AI (`GEMINI_API_KEY`), Daily.co (`DAILY_API_KEY`), and hosted Render smoke checks remain pending user credentials and explicit deployment authorization.
- **Synchronous Execution:** External API calls and resume/PDF generation run synchronously without Celery/Redis queues to remain free-tier friendly.
