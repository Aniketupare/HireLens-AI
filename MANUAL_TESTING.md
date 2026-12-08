# HireLens AI — Manual Verification & Browser Walkthrough Checklist

Use this checklist to manually verify all critical user roles and workflows on localhost or a hosted Render deployment.

## 1. Local Startup & Demo Data Preparation
1. Configure `.env` from `.env.example` (set `MONGODB_URI`, `DJANGO_SECRET_KEY`, optional `GEMINI_API_KEY`, `DAILY_API_KEY`, `GITHUB_API_TOKEN`).
2. Run checks and migrations:
   ```powershell
   .\.venv\Scripts\python.exe manage.py check
   .\.venv\Scripts\python.exe manage.py migrate
   .\.venv\Scripts\python.exe manage.py seed_demo --password "DemoPassword!2026"
   .\.venv\Scripts\python.exe manage.py createsuperuser
   .\.venv\Scripts\python.exe manage.py runserver
   ```
3. Verify `http://127.0.0.1:8000/health/` returns `{"status": "ok", "service": "hirelens-ai"}`.

## 2. Role-by-Role UI & Permission Checklist
- **Super Admin:** Sign in -> verify `/accounts/platform/` shows organization & aggregate counts, deactivate/reactivate a test org, inspect `/accounts/platform/users/`, confirm private candidate evaluations are not exposed.
- **Organization Registration & Team Invitations (Senior HR):** Register an organization (`/accounts/register/organization/`), invite an `HR` and an `Interviewer` (`/accounts/workspace/team/`), copy invite links, accept each invitation in incognito/separate session, test role toggle / organization switcher (multi-org user).
- **HR & Senior HR Hiring Pipeline:**
  1. Create & publish a job (`/workspace/jobs/new/`).
  2. Test Bulk Resume Upload (`/workspace/resumes/bulk-upload/`) and Candidate Compare (`/workspace/compare/`).
  3. Open an applicant -> shortlist -> schedule interview (`/workspace/interviews/schedule/`) with an assigned interviewer and template.
  4. Verify Daily.co room button (if `DAILY_API_KEY` set) or save a fallback `https://` meeting link (`/manual-link/`).
  5. Confirm Normal HR sees `403` if attempting Senior-HR-only decision approval, feedback approval, offer approval/issue, candidate dossier export, or candidate data erasure.
- **Candidate Flow:**
  1. Register (`/accounts/register/candidate/`), upload PDF/DOCX resume (`/candidate/profile/`), verify `Export My Data (JSON)` downloads cleanly.
  2. Connect public GitHub URL (`/candidate/github/`) and run analysis (verify neutral notice if omitted or rate-limited).
  3. Apply to published job (`/jobs/`), verify `Join Interview` button during scheduled window + `.ics` download on `/candidate/`.
  4. View published human-verified feedback; test submitting an Appeal on a rejected application.
  5. Open issued Offer (`/candidate/offers/`), download PDF, accept offer, upload fictional joining document (`.pdf`/`.png`) & toggle checklist items (`/candidate/onboarding/`).
- **Senior HR Governance & Cleanup:**
  1. Resolve appeal on `/workspace/applications/<id>/decision/`.
  2. Confirm candidate joining on `/workspace/onboarding/<id>/` -> verify application transitions from `Offered` to `Hired`.
  3. Reapply with the same candidate account to a second role -> verify Senior HR sees complete multi-application history & timeline search on `/workspace/candidates/<id>/`.
  4. Verify `Talent Pool` add/filter/archive (`/workspace/talent-pool/`).
  5. On a test candidate, verify `Authorized Candidate Data Erasure` requires exact email confirmation and deletes org files cleanly.

## 3. Responsive & Security Spot Checks
- Resize viewport to desktop (`1280x800`) and mobile (`390x844`): confirm zero horizontal scrolling and accessible sidebar toggle.
- Attempt cross-organization URL IDs (`/workspace/candidates/<other_org_id>/`, `/offers/<other_org_id>/pdf/`) and confirm `404` response.
- Verify Interviewer receives `403` on Offer Letters, Compensation, Joining Documents, and Talent Pool URLs.
