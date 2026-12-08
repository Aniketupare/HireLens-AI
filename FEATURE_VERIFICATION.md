# HireLens AI — Feature Verification Matrix

**Audit Phase:** Phase 9A (Feature Scope Frozen)  
**Comparison Baseline:** [PROJECT_SPEC.md](PROJECT_SPEC.md)  
**Runtime Stack:** Python 3.13.7, Django 6.1.4, `django-mongodb-backend` 6.1.0, MongoDB (`hirelens_ai` / `hirelens_ai_test`)

## 1. Core Architecture & Multi-Tenancy Verification

| Requirement | Implementation Location | Verification Status | Notes |
| --- | --- | --- | --- |
| Modular Django monolith on MongoDB | `hirelens/settings.py`, `accounts/`, `recruitment/`, `github_analyzer/`, `interviews/`, `ai_assistant/`, `onboarding/`, `core/` | Verified | `ObjectIdAutoField` PKs, no Redis/Celery/React/microservices added |
| 5-role RBAC (`Super Admin`, `Senior HR`, `HR`, `Interviewer`, `Candidate`) | `core/permissions.py`, `accounts/models.py` | Verified | Enforced on every backend view & service; cross-tenant lookups return `404` |
| Active organization switching & isolation | `core/middleware.py`, `accounts/views.py` (`switch_organization_view`) | Verified | Verifies `OrganizationMembership(is_active=True, organization__is_active=True)` |
| Health check & role dashboard routing | `core/views.py` (`/health/`, `/dashboard/`) | Verified | Live HTTP 200 JSON health check & role dispatch confirmed |

## 2. Authentication & Workspace Administration

| Requirement | Implementation Location | Verification Status | Notes |
| --- | --- | --- | --- |
| Email-normalized login + brute-force lockout | `accounts/models.py` (`LoginAttempt`), `accounts/views.py` | Verified | Account lockout and password validation active |
| Candidate & Organization self-registration | `accounts/views.py` (`candidate_register_view`, `organization_register_view`) | Verified | Confirmed end-to-end in headless Chrome |
| Single-use expiring team invitations + copyable link | `accounts/models.py` (`Invitation`), `templates/accounts/team_management.html` | Verified | Tested HR and Interviewer invitation creation & acceptance in browser |
| Password change / password reset flows | `accounts/urls.py` | Verified | Console email backend locally; SMTP configurable via env vars |
| Super Admin org & user toggles | `accounts/views.py` (`super_admin_dashboard`, `super_admin_users_view`) | Verified | Tested in browser & automated tests |

## 3. Jobs, ATS, Resumes, Talent Pool & Candidate Privacy

| Requirement | Implementation Location | Verification Status | Notes |
| --- | --- | --- | --- |
| Job CRUD + Draft/Published/Closed lifecycle + search/filters | `recruitment/models.py`, `recruitment/views.py` | Verified | Tested job creation, publish, board filtering, apply |
| Single & bulk (max 10 files, <=5 MB) PDF/DOCX resume parsing | `recruitment/resume_parser.py`, `recruitment/views.py` | Verified | Stored in `PROTECTED_UPLOADS_ROOT` with SHA-256 versioning |
| Application ATS tracking, shortlisting & side-by-side compare | `recruitment/models.py`, `recruitment/views.py` | Verified | Fixed open-redirect in ATS/shortlist/archive `next` redirects in Phase 9A |
| Organization-scoped Talent Pool (`active`/`archived`, search/filters) | `recruitment/models.py` (`TalentPoolEntry`), `templates/recruitment/hr_talent_pool_list.html` | Verified | Manual-only; duplicate active entry blocked; paginated in Phase 9A |
| Append-only immutable `CandidateTimelineEvent` + search | `recruitment/models.py`, `recruitment/views.py` | Verified | Added keyword `timeline_q` search alongside `event_type` in Phase 9A |
| Complete historical record access for Senior HR | `recruitment/views.py` (`hr_candidate_detail`) | Verified | Verified across reapplications, interviews, decisions, offers, onboarding |
| **Candidate data export (self-service & Senior HR dossier)** | `recruitment/views.py` (`candidate_data_export`, `hr_candidate_export`) | **Implemented & Verified in Phase 9A** | Candidate JSON excludes internal HR notes & hidden events; Senior HR only for full dossier |
| **Authorized candidate data deletion / erasure** | `recruitment/views.py` (`hr_candidate_erase`) | **Implemented & Verified in Phase 9A** | Senior HR only with email confirmation; deletes `PROTECTED_UPLOADS_ROOT` files, invokes `.authorized_erase()`, preserves other orgs |

## 4. GitHub Repository & Code Quality Verification

| Requirement | Implementation Location | Verification Status | Notes |
| --- | --- | --- | --- |
| Normalized GitHub URL/username + SSRF protection | `github_analyzer/analyzer.py`, `github_analyzer/services.py` | Verified | Phase 9A added `allow_redirects=False` and pinned host checks |
| Bounded repo/commit/file inspection & Radon/AST static analysis | `github_analyzer/services.py`, `github_analyzer/analyzer.py` | Verified | Tested live against `octocat` (8 repos) in Chrome + mocked offline tests |
| GitHub report history & alias skill verification | `github_analyzer/models.py`, `github_analyzer/views.py` | Verified | Neutral handling when GitHub URL is absent or rate-limited |

## 5. Human-Led Interviews, Daily.co & Calendar Integration

| Requirement | Implementation Location | Verification Status | Notes |
| --- | --- | --- | --- |
| Custom Interview Builder & question snapshot preservation | `interviews/models.py` (`InterviewTemplate`) | Verified | Template edits never rewrite scheduled interviews |
| Multi-round panel scheduling & conflict detection | `interviews/views.py`, `interviews/services.py` | Verified | Verified in browser and unit tests |
| Daily.co private room API + manual HTTPS fallback | `interviews/providers.py`, `interviews/views.py` | Partially Mocked | Daily.co API tested via mocks (no live `DAILY_API_KEY`); manual HTTPS fallback & Join Interview button verified live in Chrome |
| FullCalendar feeds & RFC 5545 `.ics` export | `interviews/views.py` (`icalendar`) | Verified | `.ics` download and calendar endpoints verified |
| Structured interview notes & evaluation + mandatory reason | `interviews/models.py`, `interviews/views.py` | Verified | Verified in Chrome interviewer workspace |

## 6. Grounded AI Assistance (Gemini API)

| Requirement | Implementation Location | Verification Status | Notes |
| --- | --- | --- | --- |
| Official `google-genai` SDK (`gemini-3.5-flash-lite`, `store=False`) | `ai_assistant/gemini_service.py` | Mocked / Fallback Verified | Deterministic fallbacks verified when `GEMINI_API_KEY` is absent; live Gemini key not configured in Phase 9A |
| Resume AI extraction, Overview, Question/Follow-up suggestions, Summary, Feedback draft | `ai_assistant/services.py`, `ai_assistant/schemas.py` | Verified (Fallback + Mocked) | Stored in `AIArtifact`; never auto-changes hiring decisions |
| Natural-language Resume Search & Read-only Org Recruitment Chat | `ai_assistant/search_and_chat.py` | Verified (Fallback + Mocked) | Allowlisted filter schemas; strict org isolation |

## 7. Hiring Decisions, Verified Feedback & Appeals

| Requirement | Implementation Location | Verification Status | Notes |
| --- | --- | --- | --- |
| Normal HR proposal vs. Senior HR-only final approval | `interviews/decision_services.py`, `interviews/decision_views.py` | Verified | Supports pre-interview rejection without fabricating interviews |
| Confidential HR-interviewer clarification threads | `interviews/models.py` (`ClarificationThread`) | Verified | Excluded from candidate views & exports |
| Human feedback verification with SHA-256 approval lock | `interviews/models.py` (`CandidateFeedback`) | Verified | Any edit after approval invalidates prior approval |
| Candidate appeals (`upheld` / `revised`) & stale offer withdrawal | `interviews/decision_services.py` | Verified | Verified in browser (`upheld`) and automated tests (`revised`) |

## 8. Digital Offer Letters, Onboarding & Dashboards

| Requirement | Implementation Location | Verification Status | Notes |
| --- | --- | --- | --- |
| Senior-HR-approved `Selected` eligibility gate & Senior HR offer approval | `onboarding/services.py`, `onboarding/views.py` | Verified | Normal HR blocked (`403`) from approve/issue |
| ReportLab PDF offer generation from frozen `immutable_snapshot` | `onboarding/pdf_generator.py`, `onboarding/services.py` | Verified | Stored in `PROTECTED_UPLOADS_ROOT`; downloaded live in Chrome |
| Candidate accept / decline / expiry enforcement | `onboarding/services.py`, `onboarding/views.py` | Verified | Fixed Phase 9A edge case allowing viewing post-issue withdrawn offers |
| Joining checklist, fictional joining doc uploads, HR verification, `HIRED` transition | `onboarding/models.py`, `onboarding/views.py` | Verified | Accepted offers stop at `OFFERED` until HR explicitly confirms joining (`HIRED`) |
| Role Dashboards (`Super Admin`, `HR`, `Interviewer`, `Candidate`) | `core/views.py`, `accounts/views.py`, `templates/dashboards/` | Verified | Fixed `candidate_dashboard.html` broken `<title>` block and `hr_dashboard.html` `[]` card bug in Phase 9A |
