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

## Phase 8: Offers, Onboarding & Role Dashboards

- [ ] Implement `onboarding` app: `Offer` creation, digital PDF offer letter generation (`ReportLab`), and download
- [ ] Implement candidate offer acceptance/declination and joining date management
- [ ] Implement `OnboardingChecklist`, joining document uploads, HR document verification, and progress tracking
- [ ] Implement polished role dashboards (Super Admin, HR, Interviewer, Candidate) with real Chart.js metrics, upcoming interviews, pending approvals, notifications, and search/filters
- [ ] Audit UI/UX across desktop and mobile breakpoints for accessibility, empty states, and visual consistency

---

## Phase 9: Hardening, Render Deployment & Final Verification

- [ ] Configure `render.yaml` / build script (`collectstatic`, `migrate`), Gunicorn, WhiteNoise, and persistent disk `MEDIA_ROOT`
- [ ] Verify production security settings (`DEBUG=False`, HTTPS headers, CSRF, secret env validation)
- [ ] Run full automated test suite, `manage.py check --deploy`, and manual end-to-end smoke walkthrough
- [ ] Update documentation with live deployment instructions and final status
