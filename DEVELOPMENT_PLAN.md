# HireLens AI — Development Plan

This plan breaks HireLens AI into sequential, verifiable phases. Each phase produces runnable functionality, backend permission enforcement, and automated tests before moving forward.

---

## Phase 1: Project Architecture & Initial Setup (Completed)

- [x] Inspect workspace and Python environment (`Python 3.13.7`)
- [x] Verify compatibility across Python, `Django==6.1.4`, `django-mongodb-backend==6.1.0`, `pymongo==4.20.2`, and `google-genai==3.7.0`
- [x] Define modular Django monolith architecture and 7-app responsibilities
- [x] Design MongoDB collections, embedded schemas, indexes, and tenant isolation model
- [x] Define role permission matrix, recruitment workflow, and candidate timeline model
- [x] Create initial Django project structure (`hirelens/`, `mongo_migrations/`, `core/`, `templates/`, `static/`)
- [x] Create `requirements.txt`, `.env.example`, `.gitignore`
- [x] Create `README.md`, `PROJECT_SPEC.md`, `DATABASE_SCHEMA.md`, `DEVELOPMENT_PLAN.md`
- [x] Run initial Django configuration checks and Phase 1 smoke tests

---

## Phase 2: Authentication, Multi-Tenant Workspaces & RBAC (Implemented — Atlas .env Pending)

- [x] Implement `accounts` app: custom `User` model (`AbstractBaseUser` + `PermissionsMixin` + `ObjectIdAutoField` + normalized email auth)
- [x] Implement login (with `LoginAttempt` lockout), candidate & organization registration, POST logout, profile, password change, and password reset views & templates
- [x] Implement `Organization` workspace creation, settings, optional logo, and `OrganizationMembership` (`senior_hr`, `hr`, `interviewer`)
- [x] Implement single-use token-based `Invitation` flow with expiry, revoke, and copyable invite links
- [x] Implement active-organization switching, `ActiveOrganizationMiddleware`, and backend `@org_role_required` / `@super_admin_required` / `scope_to_organization` helpers in `core`
- [x] Implement Super Admin workspace/user management and role-specific dashboard shells
- [x] Run Django system checks, migration checks, and full 20-test integration suite on separate MongoDB test database (`hirelens_ai_test`)
- [ ] Run initial `migrate` and `createsuperuser` against MongoDB Atlas once `.env` credentials are configured

---

## Phase 3: Jobs, ATS, Resume Parsing & Candidate History (Completed)

- [x] Implement `recruitment` app: `Job` CRUD, publish/close lifecycle, search/filters, and published job board for candidates
- [x] Implement `CandidatePersonalProfile` and org-scoped `CandidateProfile` supporting registered and HR-imported candidates without cross-org merging
- [x] Implement single & bulk (max 10 files, max 5 MB) PDF/DOCX `ResumeDocument` upload in protected storage with SHA-256 deduplication, deterministic parsing (`PyMuPDF`, `python-docx`), confirmation flags, and version history
- [x] Implement `JobApplication` ATS (11 statuses, Phase 3 stage transitions), factual skill-overlap calculation, shortlisting, side-by-side comparison, and confidential `InternalNote`s
- [x] Implement append-only immutable `CandidateTimelineEvent` service, paginated candidate detail history, and candidate-safe timeline filtering
- [x] Update HR, Candidate, and Super Admin dashboards with real database counts and add dev-only `seed_demo` management command
- [x] Run Django checks, MongoDB migrations, and full 28-test regression & integration suite (`hirelens_ai_test`)

---

## Phase 4: GitHub Repository & Code Quality Analysis (Completed)

- [x] Implement `github_analyzer` app: GitHub REST API client (`requests`) with optional `GITHUB_API_TOKEN`, timeouts, 60s refresh cooldown, and graceful rate-limit/error handling
- [x] Enforce strict repository caps (max 10 public repos prioritizing original non-forks, 90-day commit window, max 20 files <=100 KB each) and distinguish fork vs. original repos
- [x] Implement Python static analysis (`ast` + `radon` complexity/maintainability/docstrings) separated cleanly from non-Python structural line metrics
- [x] Implement technology & framework detection distinguishing source code, dependency manifests, and README mentions
- [x] Implement alias-based resume-vs-GitHub skill verification (`Repository evidence found`, `Partial evidence`, `Not verified`, `Analysis unavailable`), numerator/denominator coverage (`N/A` fallback), and neutral missing-GitHub handling
- [x] Integrate HR & Candidate GitHub reports and `GITHUB_ANALYZED` `CandidateTimelineEvent` history logging
- [x] Write comprehensive offline mocked unit & RBAC/isolation tests and verify full suite

---

## Phase 5: Interview Management, Daily.co & Calendar Integration

- [x] Implement `interviews` app: `InterviewTemplate` custom builder and `InterviewRound` workflow
- [x] Implement interview scheduling, panel assignment, conflict checking, rescheduling, and cancellation with reasons
- [x] Implement one-click Daily.co private room creation (`DAILY_API_KEY`) with ephemeral participant tokens, manual HTTPS fallback, and time-windowed "Join Interview" actions on Candidate & Interviewer dashboards
- [x] Implement FullCalendar JSON feed + interactive calendar view and RFC 5545 `.ics` download (`icalendar`)
- [x] Implement structured `InterviewEvaluation` form (notes, Q&A capture, rubric scores, mandatory recommendation + mandatory reason, and revision history) and DB-backed `core.Notification` alerts
- [x] Write scheduling, conflict checking, Daily.co mock, ICS generation, RBAC/isolation, and evaluation validation tests

---

## Phase 6: Grounded AI Assistance (Gemini API)

- [x] Implement `ai_assistant` app using official `google-genai` SDK (`from google import genai`) and Interactions API (`store=False`, configurable `GEMINI_MODEL`, default `gemini-3.5-flash-lite`)
- [x] Implement optional AI Resume Analysis with deterministic fallback and `ResumeDocument.extraction_source` tracking
- [x] Implement grounded AI Candidate Overview with context caching, neutral missing-GitHub handling, and timeline logging
- [x] Implement AI-assisted natural-language Resume Search via allowlisted validated schema filters and deterministic fallback
- [x] Implement AI Interview Question Suggestions in Custom Interview Builder and Adaptive Follow-Up Suggestions in Interviewer Workspace
- [x] Implement grounded AI Interview Summary (insufficient-evidence detection + revision history) and Private AI Feedback Drafts (excluded from candidate views until Phase 7 approval)
- [x] Implement read-only HR AI Recruitment Assistant chat scoped strictly to the active organization
- [x] Implement `AIArtifact`, `AssistantChatMessage`, and comprehensive mocked Gemini, fallback, security, and RBAC tests

---

## Phase 7: Hiring Decisions, HR Approvals & Candidate Appeals

- [x] Extend `InterviewEvaluation` (draft saving, `assessment_evidence`, revision preservation) & add `ClarificationThread` internal HR-interviewer discussions
- [x] Implement `CandidateFeedback` verification workflow (`AI/Manual Draft -> Interviewer Review -> HR Review -> Senior HR Approval -> Published Feedback`) with edit-invalidation hashing and candidate-safe preview
- [x] Implement `HiringDecision` workflow (`Selected` / `Rejected` / `On Hold`) with mandatory reason, Normal HR proposals, Senior HR final approval gate, pre-interview rejection support, and ATS bypass removal
- [x] Implement `CandidateAppeal` submission on rejected applications and Senior HR uphold/revise resolution workflow
- [x] Record all Phase 7 decision, evaluation, clarification, feedback, and appeal events into `CandidateTimelineEvent` and trigger `Notification` alerts
- [x] Lock governance models read-only in Django Admin and write end-to-end RBAC, approval-invalidation, isolation, and dashboard tests

---

## Phase 8: Talent Pool, Digital Offer Letters, Onboarding & Final Dashboards (Completed)

- [x] Implement organization-scoped `TalentPoolEntry` management (manual add with reason/tags/notes, duplicate active prevention, search/filter by skill/experience/role/status, archive workflow, no auto-add or auto-application side effects)
- [x] Implement `onboarding` app (`OfferLetter`, `OnboardingRecord`, `JoiningDocument`): eligibility enforced strictly after Senior-HR-approved `Selected` `HiringDecision`, Normal HR draft, Senior HR approval & issuance, version tracking & post-approval edit invalidation
- [x] Implement official PDF offer letter generation (`ReportLab`) from frozen `immutable_snapshot` data stored in `PROTECTED_UPLOADS_ROOT` with protected preview/download endpoints
- [x] Implement candidate offer response workflow (accept/decline own issued offers, expiry enforcement blocking expired acceptance, HR notifications, appeal/withdrawal invalidation)
- [x] Implement employee onboarding workflow (checklist completion tracking, joining date updates, fictional demo joining document uploads `.pdf/.docx/.png/.jpg` <= 5 MB in `PROTECTED_UPLOADS_ROOT`, manual HR `verified` / `correction_requested` review, and explicit HR joining confirmation setting `JobApplication.status = HIRED`)
- [x] Update Super Admin, HR/Senior HR, Interviewer, and Candidate dashboards with Phase 8 metrics, navigation links, `seed_demo` records, read-only Django Admin offer lock, and comprehensive regression tests

---

## Phase 9A: Application Audit, E2E Testing, Security Review & Cleanup (Completed)

- [x] Audit full codebase, URLs, forms, templates, migrations, and admin against `PROJECT_SPEC.md` (`FEATURE_VERIFICATION.md`)
- [x] Fix open-redirect vulnerabilities, candidate dashboard `<title>` markup leak, HR dashboard raw `[]` card display, resume action button clipping, and post-issue withdrawn offer visibility
- [x] Implement missing scope items: candidate self-service JSON export (`candidate_data_export`), Senior HR candidate dossier JSON export (`hr_candidate_export`), Senior HR authorized erasure (`hr_candidate_erase`), and timeline keyword search (`timeline_q`)
- [x] Harden production startup secret key checks (`DEBUG=False`), GitHub API SSRF/redirect guards, and Django Admin workflow field locks (`SECURITY_REVIEW.md`)
- [x] Execute real Chrome CDP end-to-end 35-step walkthrough + rejection/appeal + reapplication + desktop & mobile viewport screenshots (`QA_REPORT.md`, `MANUAL_TESTING.md`)
- [x] Expand and run full automated regression suite against isolated MongoDB test DB (`hirelens_ai_test`)

---

## Phase 9B: UI/UX Polishing, Visual Quality Review & External API Audit (Completed)

- [x] Inspect Phase 9A screenshots and apply consistent navy (`#172B4D`), action blue (`#2563EB`), border (`#E2E8F0`), surface (`#FFFFFF` on `#F8FAFC`), and 6px radius design tokens (`static/css/main.css`)
- [x] Simplify role dashboards (4 core HR KPIs + grouped Pipeline & Onboarding summary; `#2563EB` primary Join Interview/Meeting actions), add collapsible sections and anchor navigation to `hr_candidate_detail.html`, and clarify `AI Draft / Advisory` vs `Human-Verified` feedback controls on `interviewer_workspace.html`
- [x] Add loading-state form handlers (`data-ai-loading-form`), destructive-action confirmations (`data-confirm`), and mobile `.table-responsive` readability fixes (`UI_REVIEW.md`)
- [x] Audit Gemini, Daily.co, and GitHub API env configuration and fallback safety (`API_VERIFICATION.md`)
- [x] Re-run real headless Chrome visual verification across 4 viewports (`1440x900`, `1280x800`, `768x1024`, `390x844`) and confirm full automated test suite passes

---

## Phase 9C: Deployment Preparation, Persistent GridFS Storage, Live Audit & Portfolio Docs (Prepared — Awaiting Authorization)

- [x] Implement MongoDB GridFS persistent document storage adapter (`core/storage.py`) for resumes, resume versions, organization logos, immutable offer PDFs, joining docs, and replacement history while preserving RBAC, tenant isolation, exports, and authorized erasure
- [x] Add SHA-256 verified local-to-GridFS migration command (`migrate_local_files_to_gridfs`) and idempotent zero-shell admin bootstrap (`ensure_super_admin`)
- [x] Configure free-tier Render deployment (`render.yaml`, `build.sh`, `start.sh`, `.python-version`), production security guards (`MONGODB_URI` non-local check, strict `ALLOWED_HOSTS`, HTTPS/HSTS preload, WhiteNoise, 1-worker Gunicorn), and safe error templates (`400`, `403`, `404`, `500`)
- [x] Add GridFS, replacement history, erasure, migration, and production config regression tests (`73` total tests passing against `hirelens_ai_test`)
- [x] Author portfolio & deployment documentation (`DEPLOYMENT_GUIDE.md`, `FINAL_PROJECT_REPORT.md`, final `README.md`, `docs/screenshots/`)
- [ ] Configure live MongoDB Atlas SRV + Render outbound CIDR allowlist + live `GEMINI_API_KEY` & `DAILY_API_KEY` and execute hosted smoke verification (pending user authorization & credentials)
