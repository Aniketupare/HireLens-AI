# HireLens AI — Final Project Report (Phase 9C)

**Project Type:** Portfolio & Friends Demonstration Platform (Not Production-Certified)  
**Architecture:** Modular Django 6.1 Monolith + Official `django-mongodb-backend` + MongoDB GridFS  
**Repository Status:** Deployment-ready & cleanly audited; remote GitHub publishing and Render hosting await explicit user authorization and live service credentials.

---

## 1. Executive Summary

HireLens AI is an AI-assisted, multi-tenant recruitment, GitHub evidence, human-led interview, hiring approval, digital offer letter, and onboarding platform. Throughout every phase:
- **Human-in-the-Loop Governance:** AI never automatically screens out applicants, replaces live human interviewers, scores candidates autonomously, or issues offers/feedback without Senior HR approval.
- **Multi-Tenant Isolation:** Shared MongoDB database scoped cleanly by `Organization` (`ObjectId` keys) across 5 distinct roles (`Super Admin`, `Senior HR / Organization Admin`, `HR`, `Interviewer`, `Candidate`).
- **Ephemeral-Safe Persistence (Phase 9C):** A lightweight MongoDB GridFS adapter (`core/storage.py`) persists candidate resumes, resume version history, organization logos, immutable issued Offer PDFs, and joining documents (including replacement history) inside MongoDB rather than an ephemeral container disk.

---

## 2. Phase 9C Changes Summary

1. **MongoDB GridFS Persistent Storage (`core/storage.py`):**
   - Added `MongoGridFSBucketStorage`, `HireLensProtectedStorage` (`protected_files` bucket), and `HireLensMediaStorage` (`media_files` bucket) using the existing `pymongo` connection handle (`django.db.connection.database`).
   - Configurable `FILE_STORAGE_BACKEND` (`auto`, `gridfs`, `local`): defaults cleanly to `local` when `DEBUG=True` and `gridfs` automatically when `DEBUG=False`.
   - Enforced zero public URLs for protected buckets (`url()` raises `NotImplementedError`) and restricted active organization logo serving to `/accounts/org-logo/<file_name>` with `nosniff` headers (`accounts/views.py`, `accounts/urls.py`).
   - Updated `OfferLetter` PDF rendering (`onboarding/services.py`, `onboarding/pdf_generator.py`) to stream organization logo bytes (`logo.open("rb")`) cleanly instead of relying on local `.path`.
   - Preserved `JoiningDocument` replacement file references (`storage_name`, `file_size_bytes`) inside `version_history` and updated both exports (`candidate_data_export`, `hr_candidate_export`) and organization-scoped erasure (`hr_candidate_erase`) in `recruitment/views.py` to delete all active and historical GridFS versions inside the erasing org cleanly.
   - Added safe migration command `python manage.py migrate_local_files_to_gridfs` (SHA-256 verification before optional cleanup; never deletes source files automatically).
   - Updated `recruitment/services.py` (`clone_personal_resume_for_org`) to read through `file.storage.open(..., "rb")` so multi-organization applications in a single session never fail on closed cached handles.
2. **Render Free-Tier Configuration & Production Security (`hirelens/settings.py`, `render.yaml`, `build.sh`, `start.sh`, `.python-version`):**
   - Added Python pin `.python-version` (`3.13.7`), `build.sh` (`pip install`, `collectstatic --noinput`), `start.sh` (startup `migrate --noinput`, idempotent `ensure_super_admin`, and 1-worker/2-thread Gunicorn tuned for 512 MB RAM), and Render Blueprint `render.yaml` (`plan: free`, `healthCheckPath: /health/`, zero paid pre-deploy/disk dependencies).
   - Hardened `hirelens/settings.py` when `DJANGO_DEBUG=False`: forbids missing/placeholder/`localhost` `MONGODB_URI`, forbids wildcard `*` `ALLOWED_HOSTS`, enforces HTTPS/HSTS preload + proxy headers (`HTTP_X_FORWARDED_PROTO`, `USE_X_FORWARDED_HOST`), secure `Lax` cookies, and safe error templates (`templates/400.html`, `403.html`, `404.html`, `500.html`).
3. **Final Regression Suite (`core/test_phase9c.py`):**
   - Expanded suite from **68** to **73** automated tests covering GridFS uploads/downloads, version preservation, replacement history cleanup, cross-org access isolation, `migrate_local_files_to_gridfs` SHA-256 verification, `ensure_super_admin` idempotency, safe 404 templates, and `DEBUG=False` startup guards.

---

## 3. External Services & Hosted Verification Status

| Area | Local / Automated Status | Live / Hosted Status |
| :--- | :--- | :--- |
| **Local MongoDB (`hirelens_ai` & `hirelens_ai_test`)** | Verified (`73/73` passing integration tests including live GridFS buckets) | Hosted **MongoDB Atlas** verification **pending** user Atlas SRV URI & Render outbound CIDR allowlist |
| **Render Free Web Service** | Blueprint & startup scripts verified locally; `check --deploy --fail-level WARNING` exited `0` | Hosted deployment & live smoke test **pending** user GitHub remote authorization & Render deploy |
| **Gemini AI (`google-genai`, Interactions API)** | Mocked schema/privacy/retry tests pass; live `deterministic-fallback` verified in Chrome | Live API verification **pending** user `GEMINI_API_KEY` |
| **Daily.co Video Rooms** | Mocked room/token tests pass; manual HTTPS fallback + `.ics` verified in Chrome | Live room & 2-participant call verification **pending** user `DAILY_API_KEY` |
| **GitHub REST API** | Live `octocat` smoke test & unauthenticated rate-limit fallback observed in Phase 9A | Live PAT (`5,000 req/hr`) optional when `GITHUB_API_TOKEN` is supplied |

---

## 4. Verification Summary

- `python manage.py check --deploy --fail-level WARNING` (with simulated non-local prod env): **`System check identified no issues (0 silenced).`**
- `python manage.py check`: **`System check identified no issues (0 silenced).`**
- `python manage.py makemigrations --check --dry-run`: **`No changes detected`**
- `python manage.py migrate`: **`No migrations to apply.`**
- `pip check`: **`No broken requirements found.`**
- `python manage.py test -v 2` on `hirelens_ai_test`: **`Ran 73 tests in 391.845s — OK`** (`73 passed, 0 failed, 0 skipped`).

---

## 5. Known Limitations (Honest Scope)

1. **Free-Tier Cold Starts & Capacity:** Render Free web services spin down after 15 minutes of inactivity (~30–50s wake-up) and allow 512 MB RAM; Atlas M0 caps combined database + GridFS storage at 512 MB.
2. **Shared Regional Outbound CIDRs:** Render Free services use shared regional outbound CIDR ranges rather than exclusive dedicated static IPs (available only on Render Pro or proxy add-ons), and Atlas M0 lacks VPC peering.
3. **Synchronous Requests & Console Email Default:** Without background workers or paid SMTP add-ons, resume parsing, GitHub fetches, and Gemini requests execute synchronously within timeouts, and email defaults to console backend until SMTP env vars are provided.
4. **Portfolio Demonstration Only:** Uses fictional/synthetic demo profiles and is not audited for formal SOC2, GDPR compliance certification, or high-scale production recruiting.
