# HireLens AI — Project Specification

## 1. Project Overview

**HireLens AI** is an AI-assisted, multi-tenant recruitment and human-led interview management platform built as a clean, modular Django monolith backed by MongoDB Atlas. It is designed for small teams and organizations to manage end-to-end hiring—from job postings and bulk resume intake to GitHub verification, multi-round human interviews via Daily.co, structured evaluations, HR-approved candidate feedback, and digital onboarding—without unnecessary architectural bloat.

### 1.1 Core Design & Ethical Guardrails

1. **Human-Led Interviews Only:** AI must never conduct interviews, score candidates autonomously, or replace human interviewers.
2. **No Autonomous Hiring Decisions:** AI must never automatically select, advance, or reject candidates. Every selection/rejection recommendation requires a human decision and a mandatory written reason.
3. **Grounded AI Assistance:** AI-generated summaries, skill-gap notes, and feedback drafts must rely strictly on available parsed resumes, GitHub analysis outputs, interviewer notes, Q&A records, and rubric evaluations. AI must not fabricate observations or unrecorded interview remarks.
4. **Fair GitHub Evaluation:** Missing, empty, or private GitHub profiles must be reported neutrally as `"No public GitHub evidence available"` and never treated as dishonesty or negative signal.
5. **Privacy & No Invasive Proctoring:** No facial recognition, emotion detection, gaze tracking, camera-based proctoring, or automatic interview recording.
6. **Human-Approved Candidate Feedback:** Candidates only receive feedback after HR reviews, edits (if needed), and explicitly approves it.
7. **Multi-Tenant Isolation:** Every organization has an isolated workspace within the shared MongoDB database. Organization-scoped queries and backend authorization checks prevent cross-tenant data access.
8. **Preserved Candidate History:** When a candidate reapplies to the same organization, historical applications, resume versions, interview evaluations, reasons, and HR notes remain preserved in that organization's searchable candidate timeline.

---

## 2. Verified Technology Stack

| Layer | Technology | Verified Version / Standard | Notes |
| --- | --- | --- | --- |
| Runtime | Python | 3.13.7 (compatible with >=3.12) | Verified against `django-mongodb-backend` 6.1.0 |
| Web Framework | Django | `6.1.4` | Modular monolith |
| Database | MongoDB Atlas | Shared cluster DB (`hirelens_ai`) | Organization-level logical isolation |
| Database Integration | `django-mongodb-backend` + `pymongo` | `6.1.0` + `4.20.2` | Uses `ObjectIdAutoField`, `EmbeddedModelField`, `ArrayField` |
| Frontend | HTML5, CSS3, Vanilla JS, Bootstrap 5 | Bootstrap 5.3.x | Server-rendered Django templates; no React/Node |
| Charts & Calendar | Chart.js + FullCalendar + `icalendar` | `icalendar==7.3.2` + CDN assets | RFC 5545 `.ics` export + interactive calendar |
| AI Integration | Official Google GenAI Python SDK (`google-genai`) | `3.7.0` | `from google import genai` |
| Video Interviews | Daily.co REST API | `requests==2.34.2` | On-demand private room creation |
| GitHub Integration | GitHub REST API v3 | `requests==2.34.2` | Public repository, language, commit, README analysis |
| Resume Parsing | PyMuPDF + python-docx | `PyMuPDF==2.2`, `python-docx==1.2.0` | PDF & DOCX text extraction |
| Code Quality Analysis | Radon + Python `ast` | `radon==6.0.1` + stdlib `ast` | Cyclomatic complexity, maintainability, docstrings |
| PDF Generation | ReportLab | `reportlab==5.1.3` | Digital PDF offer letters |
| Serving & Config | Gunicorn, WhiteNoise, python-dotenv | `27.0.1`, `6.12.0`, `1.2.4` | Render-compatible configuration |

### Architecture Constraints

- Single modular Django monolith—no React, Node.js, microservices, Redis, Celery, or Kubernetes.
- All secrets stored in environment variables (`.env` locally, Render environment variables in deployment).
- Uploaded resumes, joining documents, and generated offer PDFs stored on persistent disk (`MEDIA_ROOT`).

---

## 3. Project Architecture & Django Apps

The platform is organized into seven focused Django apps plus the `hirelens` project configuration package and `mongo_migrations`:

```text
HireLens AI/
├── hirelens/           # Project settings, URLs, WSGI/ASGI, Mongo AppConfigs
├── mongo_migrations/   # ObjectIdAutoField migrations for admin, auth, contenttypes
├── core/               # Shared base models, tenant/role decorators, notifications, healthcheck, UI shell
├── accounts/           # Custom User model, auth flows, Organizations, Memberships, Invitations
├── recruitment/        # Jobs, Candidate profiles, Applications, Resumes, Shortlisting, Talent pool, Timeline
├── github_analyzer/    # GitHub REST client, Radon/AST analyzer, skill verification evidence
├── interviews/         # Interview builder, rounds, scheduling, Daily.co rooms, ICS, evaluations, decisions/appeals
├── ai_assistant/       # Grounded Gemini SDK services (overview, Q&A, summary, feedback draft, search, chat)
├── onboarding/         # Offer creation, ReportLab PDF offers, acceptance/decline, joining docs, checklist
├── templates/          # Base layout and per-app HTML5/Bootstrap 5 templates
└── static/             # Custom CSS, vanilla JS modules
```

### App Responsibilities

1. **`core`**:
   - Abstract `TimeStampedModel` and `OrganizationScopedModel` base classes.
   - Backend permission mixins/decorators (`@role_required`, `@org_required`, `TenantScopeMixin`).
   - `Notification` model & delivery helper (in-app notifications + optional SMTP alerts).
   - Shared timeline event emitter (`record_timeline_event()`).
   - Health check endpoint (`/health/`) and role-based dashboard dispatcher.
2. **`accounts`**:
   - Custom `User` model (`AbstractBaseUser` + `PermissionsMixin` with `ObjectIdAutoField`, normalized email as `USERNAME_FIELD`).
   - Login (with DB-backed `LoginAttempt` lockout protection), candidate & organization registration, POST-only logout, password reset/change, and profile management.
   - `Organization` workspace model (`company_email`, `logo`, `slug`), `OrganizationMembership` (`senior_hr`, `hr`, `interviewer`), and single-use expiring `Invitation` workflow (with copyable invite links).
   - Super Admin workspace & platform user oversight (activate/deactivate organizations and accounts).
3. **`recruitment`**:
   - `Job` CRUD (`draft`, `published`, `closed`), search/filter, applicant counts, and published job board for candidates.
   - `CandidatePersonalProfile` (self-managed registered candidate profile) and org-scoped `CandidateProfile` (supporting both registered candidates and HR-imported candidates without auto-creating logins or merging across organizations).
   - Single and bulk (max 10 files, max 5 MB) PDF/DOCX `ResumeDocument` upload in protected non-public storage (`PROTECTED_UPLOADS_ROOT`), SHA-256 duplicate fingerprinting, deterministic parsing via `PyMuPDF` and `python-docx`, explicit confirmation flags for unextracted fields, and version history.
   - `JobApplication` ATS tracking (11 statuses implemented; Phase 3 transitions active), deterministic skill-overlap calculation, shortlisting, side-by-side factual candidate comparison, confidential `InternalNote`s, and append-only immutable `CandidateTimelineEvent` audit history.
4. **`github_analyzer`**:
   - Public GitHub REST API v3 client (`requests`, optional server-side `GITHUB_API_TOKEN`) normalizing usernames/URLs and enforcing strict limits (max 10 public repos prioritizing recently updated non-forks, 90-day commit window, max 20 source files <=100 KB each, 8s HTTP timeout, 60s refresh cooldown).
   - Language distribution, commit activity, fork vs. original distinction, README/test/manifest detection, and static analysis using `radon` + Python `ast` for Python files vs. structural line metrics only for non-Python files (never executing candidate code or fabricating test coverage).
   - Explainable resume-vs-GitHub skill verification with alias matching (`JS`, `TS`, `NodeJS`, `Mongo`, `Postgres`), explicit evidence tiers (`Source code`, `Dependency manifest`, `README mention`), numerator/denominator coverage (`N/A` when insufficient), and neutral handling of missing/private GitHub evidence.
5. **`interviews`**:
   - `InterviewTemplate` (reusable organization templates with structured question and rubric blocks).
   - `InterviewRound` definitions per job and per application.
   - `Interview` & `InterviewAssignment` scheduling (panel assignment, candidate/interviewer conflict checking, date/time, timezone, rescheduling, cancellation, immutable question/criteria snapshots).
   - One-click private Daily.co room provisioning (`DAILY_API_KEY`, `DAILY_DOMAIN`, `VIDEO_PROVIDER=daily`) with participant-specific ephemeral tokens and direct time-windowed "Join Interview" links, plus optional explicitly labeled manual `https://` fallback.
   - FullCalendar month/week interactive views + JSON feeds and RFC 5545 `.ics` calendar invites (`icalendar`).
   - `InterviewNote` (private interviewer scratchpad and Q&A capture) and `InterviewEvaluation` (draft save + formal submission, rubric scores, `assessment_evidence`, Select/Reject/Hold recommendation with **mandatory written reason**, and immutable revision history).
   - Phase 7 Human-Led Governance Models:
     - `ClarificationThread` (confidential HR-interviewer questions, assigned interviewer replies, open/answered/resolved tracking)
     - `CandidateFeedback` (`AI Draft / Manual -> Interviewer Review -> HR Review -> Senior HR Approval -> Published Feedback`; exact version content hash & approval invalidation on subsequent edits)
     - `HiringDecision` (Normal HR proposals vs. Senior HR-only final approval, mandatory written reason, pre-interview rejection support, panel recommendation snapshot preserved on override, appeal revisions)
     - `CandidateAppeal` (candidate review requests on rejected applications, Senior HR uphold/revise resolution, full timeline audit trail)
6. **`ai_assistant`**:
   - Encapsulated `GeminiClientService` using the official `google-genai` SDK (`from google import genai`) and stable v1 Interactions API (`client.interactions.create(..., store=False, response_format=...)`) with Pydantic JSON schema validation, configurable `GEMINI_MODEL` (default `gemini-3.5-flash-lite`), timeouts, limited retries, and deterministic fallbacks when `GEMINI_API_KEY` is missing or unavailable.
   - Prompt-injection boundary isolation (`wrap_untrusted`), PII/secret redaction, and strictly server-side RBAC + organization scoping.
   - Grounded non-fabricating AI features:
     - Optional structured AI Resume Analysis (`ResumeDocument.extraction_source`: `deterministic` | `ai_gemini` | `fallback_deterministic`)
     - AI Candidate Overview (cached by context fingerprint; neutral missing-GitHub notice)
     - AI Interview Question Generator inside Custom Interview Builder (editable drafts requiring human approval; snapshots never overwritten)
     - Adaptive Follow-Up Question Suggestions inside the Interviewer Workspace
     - AI Interview Summary (explicitly reporting insufficient evidence when notes/evals are sparse; archived revision history)
     - Private AI Candidate Feedback Drafts (internal only until Phase 7 HR approval; confidential notes/criteria/expected answers excluded)
     - Natural-language AI Resume Search (validated allowlisted filter schema -> org-scoped ORM query + keyword fallback)
     - Read-only HR AI Recruitment Assistant chat scoped to the active organization
   - `AIArtifact` & `AssistantChatMessage` models preserving generated outputs, human edits, review timestamps, and revision history.
7. **`onboarding`**:
   - `Offer` management (compensation summary, role, joining date, expiration, status).
   - ReportLab digital PDF offer letter generation and download.
   - Candidate offer acceptance/rejection workflow.
   - `OnboardingChecklist` and tasks: joining document uploads, HR document verification (`pending` / `verified` / `rejected_reupload`), and onboarding progress tracking.

---

## 4. User Roles & Permission Matrix

Five distinct roles operate across the platform (one platform-level role, three organization-scoped roles, and the candidate role). Permissions are enforced on every backend view/endpoint, never solely in templates.

| Capability / Module | Super Admin | Senior HR / Org Admin | HR | Interviewer | Candidate |
| --- | --- | --- | --- | --- | --- |
| Platform-wide org list & status toggle | Yes | No | No | No | No |
| Platform-wide user activation toggle | Yes | No | No | No | No |
| Manage own Organization settings & logo | No (status toggle only) | Yes (own org) | No | No | No |
| Invite / manage Senior HR, HR & Interviewer members | No | Yes (own org) | No | No | No |
| Create / edit / close Job Postings | No | Yes (own org) | Yes (own org) | View assigned | View published |
| Browse public jobs & submit Application | No | No | No | No | Yes |
| Bulk upload / parse Resumes | No | Yes (own org) | Yes (own org) | No | Own resume only |
| Run AI Resume Search / Candidate Comparison | No | Yes (own org) | Yes (own org) | No | No |
| Manage Talent Pool (add / filter / archive) | No | Yes (own org) | Yes (own org) | No | No |
| View Candidate Full Org History / Reapplications | No | Yes (own org) | Authorized records | Assigned context only | Own applications |
| Trigger / view GitHub Analysis | No | Yes (own org) | Yes (own org) | Assigned candidates | Own analysis summary |
| Build Interview Templates & Rounds | No | Yes (own org) | Yes (own org) | View/suggest | No |
| Schedule / Reschedule / Cancel Interviews | No | Yes (own org) | Yes (own org) | View assigned | View own |
| Provision Daily.co Room & Join Interview | No | Yes (own org) | Yes (own org) | Assigned interviews | Own interviews |
| Use AI Interview & Follow-up Suggestions | No | Yes (own org) | Yes (own org) | Assigned interviews | No |
| Submit Interview Notes & Recommendation + Reason | No | View / comment | View / comment | Assigned interviews | No |
| Request Interviewer Clarification | No | Yes (own org) | Yes (own org) | Respond to own | No |
| Edit & Approve Candidate Feedback | No | Yes (own org) | Draft / review | No | View approved only |
| Final Hiring Decision (Select / Reject) | No | Yes (own org) | No | No | View own status |
| Submit / Review Candidate Appeal | No | Review (own org) | View | Read-only context | Submit (own rejected app) |
| Draft Offer Letter & Onboarding Setup | No | Yes (own org) | Yes (own org) | No (403) | View own issued offers |
| Approve & Issue Offer Letter + Generate PDF | No | Yes (own org) | No (403) | No (403) | Accept / Decline / Download PDF |
| Upload Joining Docs / HR Document Verification / Confirm Hired | No | Yes (own org) | Yes (own org) | No (403) | Upload own docs & update checklist |
| View In-App Notifications | Yes (platform) | Yes (own org) | Yes (own org) | Yes (own) | Yes (own) |

### Multi-Tenant Isolation Rules

1. Every tenant-owned collection carries `organization_id`.
2. Authenticated HR and Interviewer sessions track an active `organization_id` verified against `OrganizationMembership(user=request.user, organization_id=..., is_active=True)`.
3. Every queryset in HR and Interviewer views filters explicitly by `organization_id`.
4. Interviewers are additionally scoped to interviews/applications where they are assigned on the interview panel (or explicitly tagged in a clarification thread).
5. Candidates may belong to applications across multiple organizations, but each `Application` belongs strictly to one `organization_id`; candidates can only view their own applications, interview links, approved feedback, and offers—never internal HR/interviewer notes or other candidates' data.
6. Super Admin manages organizations and global health without exposing private organization candidate evaluations to unauthorized tenants.

---

## 5. Recruitment Workflow & Candidate History Model

### 5.1 Application Lifecycle States

```text
[Applied]
   ├──> [Screening] ──> [Shortlisted] ──> [Interviewing]
   │                                           │
   │                                           ├──> [Pending Decision / Clarification]
   │                                           │         │
   │                                           │         ├──> [Offer Extended] ──> [Offer Accepted] ──> [Onboarding] ──> [Hired]
   │                                           │         │                     └──> [Offer Declined]
   │                                           │         └──> [Rejected] ──> (Optional) [Appeal Submitted] ──> [Appeal Reviewed]
   └──> [Rejected] (with mandatory reason) ────┴───────────────────────────────────────────────────────────────────────────────────┘
   └──> [Withdrawn] (by Candidate)
   └──> [Talent Pool] (archived for future roles)
```

### 5.2 Candidate History & Reapplication Preservation

- A `CandidateProfile` is uniquely keyed by `(organization_id, email)` within an organization.
- Each job submission creates a new `Application` document linked to that `CandidateProfile` and `JobPosting`.
- Resumes are stored as immutable versioned `ResumeDocument` records (`version_number` incremented per candidate/application).
- Every significant state change, resume upload, GitHub analysis run, interview scheduled/rescheduled/cancelled, evaluation submitted, clarification requested/answered, feedback approved, appeal submitted/resolved, offer issued/accepted/declined, and onboarding milestone writes an append-only `CandidateTimelineEvent` document containing:
  - `organization_id`, `candidate_profile_id`, `application_id` (optional for profile-level events)
  - `event_type`, `title`, `description`
  - `actor_id`, `actor_role`, `actor_name_snapshot`
  - `metadata` (JSON payload: old/new status, reason, round number, score summary, document version)
  - `visibility` (`internal_hr`, `panel`, `candidate_visible`)
  - `created_at`
- Authorized HR users can search and filter the complete historical timeline across all past and current applications of a candidate within their organization.

---

## 6. UI/UX Standards

- **Layout:** Persistent left sidebar navigation + top context bar + structured main content area. Collapses cleanly on mobile viewports.
- **Palette:** Deep Navy (`#0f2537`, `#17344d`, `#224b6e`), crisp White surfaces (`#ffffff`), Neutral Grey canvas (`#f4f6f8`), subtle borders (`#dce2e8`), muted semantic status pills.
- **Components:** Simple data tables with column headers and clear sorting/filtering, compact forms with explicit `<label>` elements, empty states explaining the next action, loading indicators for async AI/GitHub calls, and clear inline validation/error states.
- **Forbidden Visual Patterns:** No neon accents, no glassmorphism, no excessive gradients, no decorative emojis, no oversized marketing hero sections, no fabricated metrics or placeholder charts.
